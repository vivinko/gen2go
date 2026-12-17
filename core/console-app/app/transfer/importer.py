"""グループのインポート（ZIP → このアプリ）。

取り込み先は、インポートを実行したユーザーがオーナーのグループ（自分のグループ）。
このアプリでは、1人のユーザーがオーナーになれるグループは1つなので、新しいグループは
作らない。既にあるプロンプトやナレッジストアは残し、ZIPの内容を追加する。

対応づけ:
- エクスポート元のオーナーは、インポートを実行したユーザーにする。
- メンバーは、同じメールアドレスのユーザーがいればそのユーザーをグループに加え、
  いなければ新しく作る。既にいるユーザーのパスワードなどは変えない。
- プロンプト・ナレッジストア・文書の識別子は引き継ぐ。同じ識別子が既にあれば新しく
  発行し、ZIP内の参照を書き換える。
- AIモデルはモデルクラスとモデル名、検索エンジンは名前で探す。見つからなければ
  既定のモデル（またはなし）にし、「要対応」に書く。

グループ・ユーザー・プロンプト・ナレッジストア・文書の登録は、1つのトランザクションで行う。
"""

import dataclasses
import logging
import secrets
import uuid
from typing import Any, Optional

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.db import models, transaction
from guardian.shortcuts import assign_perm

from console.models import (
    AIModel, Config, GroupMemberRole, GroupProfile, KnowledgeDocument, KnowledgeStore, OutputParam,
    Profile, Prompt, PromptExample, SearchEngine, Tool, ToolParam, UserConfig,
)
from console.utils import generate_api_key

from . import format as fmt
from .reader import ExportReader

logger = logging.getLogger(__name__)

_PROMPT_SKIP = {'id', 'group', 'identifier', 'use_model', 'use_image_model', 'knowledge_store', 'search_engine'}
_CHILD_SKIP = {'id', 'prompt', 'tool', 'invoke_prompt'}
_STORE_SKIP = {'id', 'group', 'identifier', 'embedding_model', 'image_recognize_prompt', 'deleted'}
_DOCUMENT_SKIP = {'id', 'group', 'knowledge_store', 'identifier', 'job_id', 'deleted'}
_GROUP_PROFILE_FIELDS = ('name', 'company_name', 'postal_code', 'prefecture', 'address_1', 'address_2', 'phone')
_TIMESTAMP_FIELDS = ('created_at', 'modified_at')


class ImportAborted(Exception):
    """利用者に見せてよい理由でインポートを止めるときの例外。"""


@dataclasses.dataclass
class PlannedUser:
    ref: str
    username: str
    email: str
    action: str          # 'owner' / 'existing' / 'create'
    user: Any = None     # existing のときの既存ユーザー


@dataclasses.dataclass
class ImportResult:
    counts: dict = dataclasses.field(default_factory=dict)
    actions: list = dataclasses.field(default_factory=list)
    # 新しく作ったユーザーの初期パスワード [(username, password)]（SMTPがないとき）
    initial_passwords: list = dataclasses.field(default_factory=list)
    # パスワード再設定メールを送る対象のユーザーID（SMTPがあるとき）
    password_reset_user_ids: list = dataclasses.field(default_factory=list)
    # source_user_key → 取り込み先のユーザー
    users_by_source_key: dict = dataclasses.field(default_factory=dict)
    prompt_ids: dict = dataclasses.field(default_factory=dict)      # 元の識別子 → 取り込み先の識別子
    store_ids: dict = dataclasses.field(default_factory=dict)
    document_ids: dict = dataclasses.field(default_factory=dict)
    # 元のファイルから作り直すナレッジストア（取り込み先の識別子）
    stores_to_rebuild: list = dataclasses.field(default_factory=list)

    def summary(self) -> dict:
        return {
            'counts': self.counts,
            'actions': self.actions,
            'password_reset_user_ids': self.password_reset_user_ids,
            'stores_to_rebuild': self.stores_to_rebuild,
        }


def _field_value(field: models.Field, value: Any) -> Any:
    if value is None:
        return None
    return field.to_python(value)


def assign_fields(obj: models.Model, record: dict, skip: set) -> None:
    """record の値をモデルの列に入れる。モデルにない項目は無視し、record にない列は既定値のままにする。"""
    for field in obj._meta.concrete_fields:
        if field.primary_key or field.is_relation or field.name in skip or field.name in _TIMESTAMP_FIELDS:
            continue
        if field.name not in record:
            continue
        value = record[field.name]
        if value is None and not field.null:
            continue
        setattr(obj, field.attname, _field_value(field, value))


def restore_timestamps(obj: models.Model, record: dict) -> None:
    """作成日時・更新日時（自動で入る列）を、移行元の値に戻す。"""
    values = {}
    for name in _TIMESTAMP_FIELDS:
        if record.get(name) is None:
            continue
        try:
            field = obj._meta.get_field(name)
        except models.FieldDoesNotExist:
            continue
        values[name] = _field_value(field, record[name])
    if values:
        type(obj).objects.filter(pk=obj.pk).update(**values)


class GroupImporter:
    def __init__(self, reader: ExportReader, group: Any, owner: Any, *, smtp_enabled: bool) -> None:
        self.reader = reader
        self.group = group
        self.owner = owner
        self.smtp_enabled = smtp_enabled
        self._llm_fallback: Optional[AIModel] = None
        self._configs: dict = {}
        # ZIP内の ref → (取り込み先のユーザー, 新しく作ったか, users.json の記録)
        self._user_by_ref: dict = {}
        # 元の識別子 → (取り込み先のオブジェクト, ZIP内の記録)
        self._stores: dict = {}
        self._prompts: dict = {}
        # 実行するプロンプトを後で埋めるツール [(tool, 元のプロンプト識別子, プロンプト名)]
        self._pending_tools: list = []

    # --- 事前確認 ---------------------------------------------------------------

    def plan_users(self) -> list:
        planned = []
        for record in self.reader.users:
            if record['is_owner']:
                planned.append(PlannedUser(record['ref'], record['username'], record['email'], 'owner', self.owner))
                continue
            existing = _find_user_by_email(record['email']) if record['email'] else None
            if existing is not None:
                planned.append(PlannedUser(record['ref'], record['username'], record['email'], 'existing', existing))
            else:
                planned.append(PlannedUser(record['ref'], record['username'], record['email'], 'create'))
        return planned

    def preview(self) -> dict:
        """取り込む前に画面に出す内容（何も登録しない）。"""
        manifest = self.reader.manifest
        users = [
            {'username': p.username, 'email': p.email, 'action': p.action}
            for p in self.plan_users()
        ]
        missing_models = set()
        for prompt in self.reader.prompts:
            for key in ('use_model', 'use_image_model'):
                ref = prompt.get(key)
                if ref and self._find_model(ref) is None:
                    missing_models.add(_model_label(ref))
        rebuild = []
        for store in self.reader.stores:
            ref = store.data.get('embedding_model')
            if not store.data['has_vectors'] or ref is None or self._find_embedding_model(ref) is None:
                rebuild.append(store.data['name'])
            if ref and self._find_embedding_model(ref) is None:
                missing_models.add(_model_label(ref))
        return {
            'source': manifest['source'],
            'exported_at': manifest['exported_at'],
            'options': manifest['options'],
            'counts': manifest['counts'],
            'warnings': manifest.get('warnings', []),
            'group_name': self._source_group_name(),
            'users': users,
            'missing_models': sorted(missing_models),
            'stores_to_rebuild': rebuild,
        }

    def _source_group_name(self) -> str:
        """エクスポート元のグループの表示名。accounts.utils.get_group_name と同じ順で決める。"""
        group = self.reader.group
        if group.get('company_name'):
            return group['company_name']
        owner = next((record for record in self.reader.users if record['is_owner']), None)
        if owner is not None:
            return '%s のグループ' % owner['username']
        return group.get('name') or ''

    # --- 取り込み ---------------------------------------------------------------

    def run(self) -> ImportResult:
        result = ImportResult()
        with transaction.atomic():
            self._import_group(result)
            self._import_users(result)
            self._import_stores(result)
            self._import_prompts(result)
            self._link_references(result)
            self._import_user_configs(result)
        return result

    def _import_group(self, result: ImportResult) -> None:
        record = self.reader.group
        profile = GroupProfile.objects.get(group=self.group)
        for name in _GROUP_PROFILE_FIELDS:
            value = record.get(name)
            if value:
                setattr(profile, name, value)
        profile.save()
        self._configs = dict(record.get('configs', {}))

    def _import_users(self, result: ImportResult) -> None:
        records = {r['ref']: r for r in self.reader.users}
        created = 0
        for planned in self.plan_users():
            record = records[planned.ref]
            if planned.action == 'owner':
                user = self.owner
            elif planned.action == 'existing':
                user = planned.user
                self.group.user_set.add(user)
                self._set_role(user, record['role'])
                result.actions.append(f'ユーザー「{record["username"]}」は、既にいるユーザー「{user.username}」（{user.email}）としてグループに加えました。')
            else:
                user = self._create_user(record, result)
                self.group.user_set.add(user)
                self._set_role(user, record['role'])
                created += 1
            if record.get('source_user_key'):
                result.users_by_source_key[record['source_user_key']] = user
            self._user_by_ref[planned.ref] = (user, planned.action == 'create', record)
        result.counts['users'] = len(records)
        result.counts['users_created'] = created

    def _set_role(self, user: Any, role: str) -> None:
        GroupMemberRole.objects.update_or_create(group=self.group, user=user, defaults={'role': role})

    def _create_user(self, record: dict, result: ImportResult) -> Any:
        from allauth.account.models import EmailAddress

        User = get_user_model()
        user = User(
            username=_unique_username(record['username'] or record['email'].split('@')[0] or 'user'),
            email=record['email'],
            first_name=record.get('first_name') or '',
            last_name=record.get('last_name') or '',
            is_active=bool(record.get('is_active', True)),
        )
        joined = fmt.parse_iso(record.get('date_joined'))
        if joined is not None:
            user.date_joined = joined
        password = record.get('password')
        initial = None
        if password and _is_usable_hash(password):
            user.password = password
        elif self.smtp_enabled:
            user.set_unusable_password()
        else:
            initial = secrets.token_urlsafe(12)
            user.set_password(initial)
        user.save()
        if initial is not None:
            result.initial_passwords.append((user.username, initial))
        elif not user.has_usable_password():
            result.password_reset_user_ids.append(user.pk)

        profile_record = record.get('profile') or {}
        Profile.objects.filter(user=user).update(
            first_name=profile_record.get('first_name') or user.first_name,
            last_name=profile_record.get('last_name') or user.last_name,
        )
        emails = record.get('emails') or []
        if not emails and record['email']:
            emails = [{'email': record['email'], 'verified': False, 'primary': True}]
        for email in emails:
            if EmailAddress.objects.filter(email__iexact=email['email']).exists():
                continue
            EmailAddress.objects.create(
                user=user, email=email['email'],
                verified=bool(email.get('verified')), primary=bool(email.get('primary')),
            )
        return user

    def _import_stores(self, result: ImportResult) -> None:
        documents = 0
        # 一覧は作成順に並ぶので、ZIP内のフォルダ名の順ではなく、移行元の作成日時の順に作る
        for store_reader in sorted(self.reader.stores, key=_creation_order):
            record = store_reader.data
            identifier = _available_identifier(KnowledgeStore, record['identifier'])
            if identifier != record['identifier']:
                result.actions.append(f'ナレッジストア「{record["name"]}」の識別子は既に使われていたため、新しい識別子にしました。')
            store = KnowledgeStore(group=self.group, identifier=identifier)
            assign_fields(store, record, _STORE_SKIP)
            ref = record.get('embedding_model')
            embedding = self._find_embedding_model(ref) if ref else None
            rebuild = not record['has_vectors'] or embedding is None
            if embedding is None:
                embedding = _default_model(AIModel.MODEL_TYPE_EMBEDDING)
                if ref is not None:
                    result.actions.append(
                        f'ナレッジストア「{record["name"]}」の埋め込みモデル {_model_label(ref)} がないため、'
                        f'{_model_label_of(embedding)} にしました。元のファイルから作り直します。'
                    )
            store.embedding_model = embedding
            store.save()
            restore_timestamps(store, record)
            for perm in ('view', 'change', 'delete'):
                assign_perm(f'console.{perm}_knowledgestore', self.group, store)
            result.store_ids[record['identifier']] = identifier
            if rebuild:
                result.stores_to_rebuild.append(identifier)

            created = []
            for document_record in record['documents']:
                doc_identifier = document_record['identifier']
                doc_identifier = _available_identifier(KnowledgeDocument, doc_identifier)
                document = KnowledgeDocument(group=self.group, knowledge_store=store, identifier=doc_identifier)
                assign_fields(document, document_record, _DOCUMENT_SKIP)
                document.save()
                restore_timestamps(document, document_record)
                result.document_ids[document_record['identifier']] = doc_identifier
                created.append(document.pk)
            if created:
                queryset = KnowledgeDocument.objects.filter(pk__in=created)
                for perm in ('view', 'change', 'delete'):
                    assign_perm(f'console.{perm}_knowledgedocument', self.group, queryset)
            documents += len(created)
            self._stores[record['identifier']] = (store, record)
        result.counts['knowledge_stores'] = len(self.reader.stores)
        result.counts['knowledge_documents'] = documents

    def _import_prompts(self, result: ImportResult) -> None:
        for record in self.reader.prompts:
            identifier = _available_identifier(Prompt, record['identifier'])
            if identifier != record['identifier']:
                result.actions.append(f'プロンプト「{record["name"]}」の識別子は既に使われていたため、新しい識別子にしました。'
                                      '埋め込みや外部連携の設定を変えてください。')
            prompt = Prompt(group=self.group, identifier=identifier)
            assign_fields(prompt, record, _PROMPT_SKIP)
            if not prompt.api_key:
                prompt.api_key = generate_api_key()
            prompt.use_model = self._prompt_model(record, 'use_model', result, required=True)
            prompt.use_image_model = self._prompt_model(record, 'use_image_model', result, required=False)
            store_identifier = record.get('knowledge_store')
            if store_identifier:
                store = self._stores.get(store_identifier)
                if store is not None:
                    prompt.knowledge_store = store[0]
                else:
                    result.actions.append(f'プロンプト「{record["name"]}」のナレッジストアがZIPにないため、ナレッジストアなしにしました。')
            engine_ref = record.get('search_engine')
            if engine_ref:
                engine = SearchEngine.objects.filter(name=engine_ref.get('name'), enabled=True).order_by('sort_order').first()
                if engine is None:
                    result.actions.append(f'プロンプト「{record["name"]}」の検索エンジン「{engine_ref.get("name")}」がないため、検索エンジンなしにしました。')
                prompt.search_engine = engine
            prompt.save()
            restore_timestamps(prompt, record)
            for perm in ('view', 'change', 'delete'):
                assign_perm(f'console.{perm}_prompt', self.group, prompt)
            self._import_prompt_children(prompt, record)
            result.prompt_ids[record['identifier']] = identifier
            self._prompts[record['identifier']] = (prompt, record)
        result.counts['prompts'] = len(self.reader.prompts)

    def _import_prompt_children(self, prompt: Prompt, record: dict) -> None:
        for example_record in record.get('examples', []):
            example = PromptExample(prompt=prompt)
            assign_fields(example, example_record, _CHILD_SKIP)
            if not example.identifier or PromptExample.objects.filter(identifier=example.identifier).exists():
                example.identifier = uuid.uuid4()
            example.save()
            restore_timestamps(example, example_record)
        for param_record in record.get('output_params', []):
            param = OutputParam(prompt=prompt)
            assign_fields(param, param_record, _CHILD_SKIP)
            param.save()
            restore_timestamps(param, param_record)
        for tool_record in record.get('tools', []):
            tool = Tool(prompt=prompt)
            assign_fields(tool, tool_record, _CHILD_SKIP)
            tool.save()
            restore_timestamps(tool, tool_record)
            if tool_record.get('invoke_prompt'):
                self._pending_tools.append((tool, tool_record['invoke_prompt'], record['name']))
            for param_record in tool_record.get('params', []):
                param = ToolParam(tool=tool)
                assign_fields(param, param_record, _CHILD_SKIP)
                param.save()
                restore_timestamps(param, param_record)

    def _prompt_model(self, record: dict, key: str, result: ImportResult, *, required: bool) -> Optional[AIModel]:
        ref = record.get(key)
        model = self._find_model(ref) if ref else None
        if model is not None:
            return model
        if not required:
            if ref is not None:
                result.actions.append(f'プロンプト「{record["name"]}」の画像生成モデル {_model_label(ref)} がないため、未設定にしました。')
            return None
        if self._llm_fallback is None:
            self._llm_fallback = _default_model(AIModel.MODEL_TYPE_LLM)
        if self._llm_fallback is None:
            raise ImportAborted('使えるLLMのモデルが1つもありません。管理画面でAIモデルを有効にしてから、もう一度お試しください。')
        label = _model_label(ref) if ref else '（未設定）'
        result.actions.append(f'プロンプト「{record["name"]}」のモデル {label} がないため、{_model_label_of(self._llm_fallback)} にしました。')
        return self._llm_fallback

    def _link_references(self, result: ImportResult) -> None:
        """プロンプトを指す参照（他のプロンプトより後に作られるもの）を埋める。"""
        for tool, invoke_identifier, prompt_name in self._pending_tools:
            target = self._prompts.get(invoke_identifier)
            if target is None:
                result.actions.append(f'プロンプト「{prompt_name}」のツール「{tool.name}」が実行するプロンプトがZIPにないため、未設定にしました。')
                continue
            Tool.objects.filter(pk=tool.pk).update(invoke_prompt=target[0])
        for store, record in self._stores.values():
            image_prompt = record.get('image_recognize_prompt')
            if image_prompt and image_prompt in self._prompts:
                KnowledgeStore.objects.filter(pk=store.pk).update(image_recognize_prompt=self._prompts[image_prompt][0])
        for key, value in self._configs.items():
            if key in fmt.EXCLUDED_GROUP_CONFIG_KEYS:
                continue
            value = result.prompt_ids.get(value, value)
            config, created = Config.objects.update_or_create(
                group=self.group, config_key=key, defaults={'config_value': value},
            )
            if created:
                assign_perm('manage.change_config', self.group, config)

    def _import_user_configs(self, result: ImportResult) -> None:
        for user, created, record in self._user_by_ref.values():
            if not created:
                continue
            for key, value in (record.get('user_configs') or {}).items():
                if key in fmt.EXCLUDED_USER_CONFIG_KEYS:
                    continue
                UserConfig.objects.update_or_create(
                    user=user, config_key=key, defaults={'config_value': result.prompt_ids.get(value, value)},
                )

    # --- モデルの対応づけ -------------------------------------------------------

    def _find_model(self, ref: dict) -> Optional[AIModel]:
        return (
            AIModel.objects.filter(ai_model_class=ref.get('ai_model_class'), ai_model_name=ref.get('ai_model_name'), enabled=True)
            .exclude(ai_model_type=AIModel.MODEL_TYPE_EMBEDDING)
            .order_by('sort_order', 'id').first()
        )

    def _find_embedding_model(self, ref: dict) -> Optional[AIModel]:
        return (
            AIModel.objects.filter(
                ai_model_type=AIModel.MODEL_TYPE_EMBEDDING, ai_model_class=ref.get('ai_model_class'),
                ai_model_name=ref.get('ai_model_name'), dimensions=ref.get('dimensions'), enabled=True,
            ).order_by('sort_order', 'id').first()
        )


def _creation_order(store_reader: Any) -> tuple:
    try:
        created_at = fmt.parse_iso(store_reader.data.get('created_at'))
    except fmt.FormatError:
        created_at = None
    return (created_at is None, created_at.timestamp() if created_at else 0.0, store_reader.folder)


def _find_user_by_email(email: str) -> Optional[Any]:
    from allauth.account.models import EmailAddress

    User = get_user_model()
    address = EmailAddress.objects.filter(email__iexact=email).select_related('user').first()
    if address is not None:
        return address.user
    return User.objects.filter(email__iexact=email).order_by('pk').first()


def _unique_username(base: str) -> str:
    User = get_user_model()
    max_length = User._meta.get_field('username').max_length
    base = base[:max_length]
    candidate = base
    number = 2
    while User.objects.filter(username__iexact=candidate).exists():
        suffix = f'_{number}'
        candidate = base[:max_length - len(suffix)] + suffix
        number += 1
    return candidate


def _available_identifier(model: type, identifier: str) -> str:
    """identifier が空いていればそのまま、使われていれば新しい識別子を返す。削除済みの行も数える。"""
    if model._base_manager.filter(identifier=identifier).exists():
        return str(uuid.uuid4())
    return identifier


def _is_usable_hash(value: str) -> bool:
    try:
        identify_hasher(value)
        return True
    except ValueError:
        return False


def _default_model(model_type: str) -> Optional[AIModel]:
    return AIModel.objects.filter(ai_model_type=model_type, enabled=True).order_by('sort_order', 'id').first()


def _model_label(ref: dict) -> str:
    return f'{ref.get("ai_model_class")} / {ref.get("ai_model_name")}'


def _model_label_of(model: Optional[AIModel]) -> str:
    if model is None:
        return '（なし）'
    return f'{model.ai_model_class} / {model.ai_model_name}'
