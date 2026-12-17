"""Djangoのモデルからのグループの読み出し（エクスポートの読み出し元の共通部分）。

グループ・ユーザー・プロンプト・ナレッジストア・文書・日次集計は、セルフホスト版とSaaS版で
同じモデルにあるので、ここで読む。環境によって置き場所が違うもの（元のファイルのストレージ、
ベクトル用DB、生成ログ・会話履歴）は、サブクラスが次のメソッドで受け持つ。

    storage() -> (S3クライアント, バケット名)
    vector_connection() -> ベクトル用DB（gen2go_ks）へのDB-APIの接続
    generation_logs(since) / message_histories()

このファイルは、セルフホスト版とSaaS版で同じ内容にする（Django 4.2でも動く書き方にする）。
"""

import json
import logging
import os
from typing import Any, Iterable, Iterator, Optional

from botocore.exceptions import ClientError
from django.db import models

from accounts.utils import generate_user_hash
from console.models import (
    AIModel, ChatAnalyticsDaily, Config, GroupMemberRole, GroupProfile, KnowledgeDocument, KnowledgeStore,
    OutputParam, Profile, Prompt, PromptExample, SearchEngine, Tool, ToolParam, UserConfig,
)

from .. import format as fmt
from ..exporter import ExportedDocument, ExportedStore, ExportOptions, VectorRow

logger = logging.getLogger(__name__)

_FETCH_SIZE = 500

# 各モデルで、ZIPに書かない列（連番ID・グループ・別に書く参照）。
_PROMPT_EXCLUDE = {'id', 'group', 'use_model', 'use_image_model', 'knowledge_store', 'search_engine'}
_CHILD_EXCLUDE = {'id', 'prompt', 'tool'}
_STORE_EXCLUDE = {'id', 'group', 'embedding_model', 'image_recognize_prompt', 'deleted'}
_DOCUMENT_EXCLUDE = {'id', 'group', 'knowledge_store', 'job_id', 'deleted'}
_ANALYTICS_EXCLUDE = {'id', 'group'}


def model_fields(obj: models.Model, exclude: set) -> dict:
    """モデルの列を辞書にする（外部キーは含めない。呼び出し側で参照に置き換える）。"""
    record = {}
    for field in obj._meta.concrete_fields:
        if field.name in exclude or field.is_relation:
            continue
        record[field.name] = field.value_from_object(obj)
    return record


def ai_model_ref(ai_model: Any, *, with_dimensions: bool = False) -> Optional[dict]:
    if ai_model is None:
        return None
    ref = {
        'ai_model_class': ai_model.ai_model_class,
        'ai_model_name': ai_model.ai_model_name,
        'name': ai_model.name,
    }
    if with_dimensions:
        ref['dimensions'] = int(ai_model.dimensions or 0)
    return ref


def _related(obj: models.Model, field_name: str) -> Any:
    """参照先を返す。参照先の行がない（DO_NOTHINGで消された）ときは None。"""
    try:
        return getattr(obj, field_name)
    except models.ObjectDoesNotExist:
        return None


def object_key(store_identifier: Any, document: KnowledgeDocument) -> str:
    """元のファイルのオブジェクトキー（アップロード時と同じ位置）。"""
    return f'{store_identifier}/{document.identifier}/{document.source}'


def legacy_object_key(document: KnowledgeDocument) -> Optional[str]:
    """以前の登録方法で置いた元のファイルの位置（<ストアUUID>/<ジョブID>/<source>）。"""
    if not document.job_id or not document.source:
        return None
    return f'{document.knowledge_store.identifier}/{document.job_id}/{document.source}'


def vector_table_name(store_identifier: Any) -> str:
    """ナレッジストアの識別子から、ベクトルのテーブル名（PGVectorStoreが付ける data_<32桁>）を返す。"""
    return 'data_' + str(store_identifier).replace('-', '')


def zip_file_name(document: KnowledgeDocument) -> str:
    """ZIP内のファイル名の元。アップロード時の名前に、保存した形式の拡張子がなければ付ける。"""
    name = document.text_source or document.source or ''
    ext = os.path.splitext(document.source or '')[1]
    if ext and not name.lower().endswith(ext.lower()):
        name = f'{name}{ext}'
    return name


class DjangoModelSource:
    def __init__(self, group: Any, options: ExportOptions) -> None:
        self.group_obj = group
        self.options = options
        self.profile = GroupProfile.objects.filter(group=group).select_related('owner_user').first()
        if self.profile is None or self.profile.owner_user is None:
            raise ValueError(f'group {group.pk} has no owner')
        self._prompt_identifiers: Optional[list] = None
        self._s3 = None
        self._bucket = None

    # --- グループ・ユーザー・プロンプト ------------------------------------

    def group(self) -> dict:
        profile = self.profile
        configs = {
            config.config_key: config.config_value
            for config in Config.objects.filter(group=self.group_obj).order_by('id')
            if config.config_key not in fmt.EXCLUDED_GROUP_CONFIG_KEYS
        }
        return {
            'name': profile.name or self.group_obj.name,
            'company_name': profile.company_name,
            'postal_code': profile.postal_code,
            'prefecture': profile.prefecture,
            'address_1': profile.address_1,
            'address_2': profile.address_2,
            'phone': profile.phone,
            'created_at': profile.created_at,
            'configs': configs,
            # 生成ログはAIモデル・検索エンジンを移行元の連番IDで持つので、移行先で対応づけるための一覧
            'ai_models': [
                {'id': model.pk, 'ai_model_type': model.ai_model_type, **ai_model_ref(model)}
                for model in AIModel.objects.order_by('id')
            ],
            'search_engines': [
                {'id': engine.pk, 'name': engine.name} for engine in SearchEngine.objects.order_by('id')
            ],
        }

    def users(self) -> list:
        from allauth.account.models import EmailAddress

        owner = self.profile.owner_user
        members = [owner]
        if self.options.include_members:
            members += list(self.group_obj.user_set.exclude(pk=owner.pk).order_by('pk'))
        roles = {
            role.user_id: role.role
            for role in GroupMemberRole.objects.filter(group=self.group_obj)
        }
        records = []
        for number, user in enumerate(members, start=1):
            is_owner = user.pk == owner.pk
            profile = Profile.objects.filter(user=user).first()
            records.append({
                'ref': f'u{number}',
                'is_owner': is_owner,
                'username': user.username,
                'email': user.email or '',
                'emails': [
                    {'email': address.email, 'verified': address.verified, 'primary': address.primary}
                    for address in EmailAddress.objects.filter(user=user).order_by('id')
                ],
                'first_name': user.first_name,
                'last_name': user.last_name,
                'profile': {
                    'first_name': profile.first_name,
                    'last_name': profile.last_name,
                } if profile else None,
                'is_active': user.is_active,
                'date_joined': user.date_joined,
                'last_login': user.last_login,
                'password': None if is_owner else self._password(user),
                'role': 'CREATOR' if is_owner else roles.get(user.pk, 'CREATOR'),
                'user_configs': {
                    config.config_key: config.config_value
                    for config in UserConfig.objects.filter(user=user).order_by('id')
                    if config.config_key not in fmt.EXCLUDED_USER_CONFIG_KEYS
                },
                'source_user_key': generate_user_hash(user),
            })
        return records

    def _password(self, user: Any) -> Optional[str]:
        if not self.options.include_password_hashes:
            return None
        if not user.password or not user.has_usable_password():
            return None
        return user.password

    def prompts(self) -> list:
        records = []
        queryset = (
            Prompt.objects.filter(group=self.group_obj)
            .select_related('use_model', 'use_image_model', 'knowledge_store', 'search_engine')
            .order_by('id')
        )
        for prompt in queryset:
            record = model_fields(prompt, _PROMPT_EXCLUDE)
            record['use_model'] = ai_model_ref(_related(prompt, 'use_model'))
            record['use_image_model'] = ai_model_ref(_related(prompt, 'use_image_model'))
            store = _related(prompt, 'knowledge_store')
            record['knowledge_store'] = str(store.identifier) if store and not store.deleted else None
            engine = _related(prompt, 'search_engine')
            record['search_engine'] = {'name': engine.name} if engine else None
            record['examples'] = [
                model_fields(example, _CHILD_EXCLUDE)
                for example in PromptExample.objects.filter(prompt=prompt).order_by('id')
            ]
            record['output_params'] = [
                model_fields(param, _CHILD_EXCLUDE)
                for param in OutputParam.objects.filter(prompt=prompt).order_by('id')
            ]
            record['tools'] = [self._tool(tool) for tool in Tool.objects.filter(prompt=prompt).order_by('id')]
            records.append(record)
        return records

    def _tool(self, tool: Tool) -> dict:
        record = model_fields(tool, _CHILD_EXCLUDE | {'invoke_prompt'})
        invoke_prompt = _related(tool, 'invoke_prompt')
        record['invoke_prompt'] = str(invoke_prompt.identifier) if invoke_prompt else None
        record['params'] = [
            model_fields(param, _CHILD_EXCLUDE)
            for param in ToolParam.objects.filter(tool=tool).order_by('id')
        ]
        return record

    def prompt_identifiers(self) -> list:
        if self._prompt_identifiers is None:
            self._prompt_identifiers = [
                str(identifier)
                for identifier in Prompt.objects.filter(group=self.group_obj).values_list('identifier', flat=True)
            ]
        return self._prompt_identifiers

    # --- ナレッジストア -------------------------------------------------------

    def knowledge_stores(self) -> Iterator[ExportedStore]:
        queryset = (
            KnowledgeStore.objects.filter(group=self.group_obj)
            .select_related('embedding_model', 'image_recognize_prompt')
            .order_by('id')
        )
        for store in queryset:
            record = model_fields(store, _STORE_EXCLUDE)
            record['embedding_model'] = ai_model_ref(_related(store, 'embedding_model'), with_dimensions=True)
            image_prompt = _related(store, 'image_recognize_prompt')
            record['image_recognize_prompt'] = str(image_prompt.identifier) if image_prompt else None
            reason = None
            if store.indexer_mode and store.indexer_mode != fmt.VECTOR_INDEXER_MODE:
                reason = f'インデキサーモード {store.indexer_mode} のベクトルは移せません'
            elif record['embedding_model'] is None:
                reason = '埋め込みモデルが設定されていません'
            yield ExportedStore(record=record, handle=store, vectors_unavailable_reason=reason)

    def documents(self, store: ExportedStore) -> Iterator[ExportedDocument]:
        store_obj = store.handle
        for document in KnowledgeDocument.objects.filter(knowledge_store=store_obj).select_related('knowledge_store').order_by('id').iterator():
            record = model_fields(document, _DOCUMENT_EXCLUDE)
            filename = None
            if document.source_type in fmt.FILE_SOURCE_TYPES:
                record['object_key'] = object_key(store_obj.identifier, document)
                filename = zip_file_name(document)
            yield ExportedDocument(record=record, handle=document, filename=filename)

    def open_file(self, document: ExportedDocument) -> Optional[Any]:
        key = document.record.get('object_key')
        if not key:
            return None
        if self._s3 is None:
            self._s3, self._bucket = self.storage()
        keys = [key]
        legacy = legacy_object_key(document.handle) if document.handle is not None else None
        if legacy and legacy != key:
            keys.append(legacy)
        for candidate in keys:
            try:
                return self._s3.get_object(Bucket=self._bucket, Key=candidate)['Body']
            except ClientError as exc:
                code = exc.response.get('Error', {}).get('Code')
                if code not in ('NoSuchKey', '404', 'NotFound'):
                    raise
        logger.warning('knowledge file not found: %s', key)
        return None

    def vectors(self, store: ExportedStore) -> Optional[Iterator[VectorRow]]:
        return _iter_vectors(self.vector_connection(), vector_table_name(store.record['identifier']))

    # --- 環境ごとの置き場所 -------------------------------------------------------

    def storage(self) -> tuple:
        """元のファイルを置いているストレージ（S3クライアント, バケット名）。"""
        raise NotImplementedError

    def vector_connection(self) -> Any:
        """ベクトル用DB（gen2go_ks）へのDB-APIの接続。読み終えたら閉じる。"""
        raise NotImplementedError

    # --- ログ -----------------------------------------------------------------

    def generation_logs(self, since: Any) -> Iterable[dict]:
        raise NotImplementedError

    def message_histories(self) -> Iterable[dict]:
        raise NotImplementedError

    def chat_analytics_daily(self, since: Any) -> Iterator[dict]:
        queryset = ChatAnalyticsDaily.objects.filter(group=self.group_obj)
        if since is not None:
            queryset = queryset.filter(date__gte=since.date())
        for row in queryset.order_by('date', 'id').iterator(chunk_size=_FETCH_SIZE):
            yield model_fields(row, _ANALYTICS_EXCLUDE)


def _as_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    return json.loads(value)


def _iter_vectors(conn: Any, table_name: str) -> Iterator[VectorRow]:
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT to_regclass(%s)', (f'public.{table_name}',))
            if cur.fetchone()[0] is None:
                return
        # 名前付きカーソル（サーバー側カーソル）で少しずつ読む
        with conn.cursor(name='gen2go_export_vectors') as cur:
            cur.itersize = _FETCH_SIZE
            cur.execute(
                f'SELECT node_id, text, metadata_, embedding::real[] FROM public."{table_name}" ORDER BY id'
            )
            for node_id, text, metadata, embedding in cur:
                yield VectorRow(
                    node_id=node_id,
                    text=text or '',
                    metadata=_as_dict(metadata) if metadata is not None else {},
                    embedding=embedding or [],
                )
    finally:
        conn.close()
