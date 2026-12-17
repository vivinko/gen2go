import json
import os
import tempfile
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, TransactionTestCase

from console import ai_model_transfer
from console.ai_model_transfer import LOCAL_ID_START, TransferError
from console.management.commands.seed_ai_models import SEED_FILE
from console.models import AIModel


def _record(**overrides):
    record = {
        'name': 'Model', 'enabled': True, 'sort_order': 0, 'ai_model_type': 'LLM',
        'ai_model_class': 'OPENAI', 'ai_model_name': 'model-a', 'options': '',
        'consumption_credits': 1, 'dimensions': 0, 'support_image': False, 'support_pdf': False,
        'consumption_credits_ft': None, 'input_token_price': 1, 'output_token_price': 2,
        'memo': '', 'model_card_url': None,
    }
    record.update(overrides)
    return record


def _document(*records):
    return {'format': ai_model_transfer.FORMAT, 'version': ai_model_transfer.VERSION, 'models': list(records)}


def _import(document, update=False):
    records = ai_model_transfer.parse_document(json.loads(json.dumps(document)))
    plan = ai_model_transfer.plan_import(records, update=update)
    ai_model_transfer.apply_plan(plan)
    return plan


def _next_id():
    return AIModel.objects.create(**_record(name='local', ai_model_name='local-model')).id


class SeedAIModelsTests(TestCase):
    def test_seed_keeps_ids_and_reserves_local_ids(self):
        call_command('seed_ai_models', stdout=StringIO())
        seed = json.loads(SEED_FILE.read_text(encoding='utf-8'))['models']
        self.assertEqual(AIModel.objects.count(), len(seed))
        for entry in seed:
            model = AIModel.objects.get(pk=entry['id'])
            self.assertEqual(model.ai_model_name, entry['ai_model_name'])
            self.assertEqual(model.enabled, entry['enabled'])
        first = AIModel.objects.get(pk=seed[0]['id'])
        self.assertEqual(first.created_at.isoformat(), seed[0]['created_at'])
        self.assertGreaterEqual(_next_id(), LOCAL_ID_START)

    def test_seed_disables_unknown_model_classes(self):
        call_command('seed_ai_models', stdout=StringIO())
        known = {choice for choice, _ in AIModel.MODEL_CLASS_CHOICES}
        unknown = AIModel.objects.exclude(ai_model_class__in=known)
        self.assertFalse(unknown.filter(enabled=True).exists())

    def test_seed_skips_when_table_has_rows(self):
        AIModel.objects.create(**_record())
        call_command('seed_ai_models', stdout=StringIO())
        self.assertEqual(AIModel.objects.count(), 1)

    def test_seed_can_be_disabled(self):
        with mock.patch.dict(os.environ, {'SEED_AI_MODELS': '0'}):
            call_command('seed_ai_models', stdout=StringIO())
        self.assertEqual(AIModel.objects.count(), 0)


class ImportAIModelsTests(TestCase):
    def test_creates_with_given_id(self):
        _import(_document(_record(id=42, created_at='2024-01-02T03:04:05+00:00')))
        model = AIModel.objects.get(pk=42)
        self.assertEqual(model.ai_model_name, 'model-a')
        self.assertEqual(model.created_at.isoformat(), '2024-01-02T03:04:05+00:00')
        self.assertGreaterEqual(_next_id(), LOCAL_ID_START)

    def test_next_id_follows_imported_ids_above_local_start(self):
        _import(_document(_record(id=LOCAL_ID_START + 50)))
        self.assertEqual(_next_id(), LOCAL_ID_START + 51)

    def test_same_model_is_reported_but_not_updated_without_flag(self):
        _import(_document(_record(id=1, input_token_price=1)))
        plan = _import(_document(_record(id=1, input_token_price=5)))
        self.assertEqual(len(plan.differs), 1)
        self.assertEqual(plan.differs[0].diff, {'input_token_price': (1.0, 5)})
        self.assertEqual(AIModel.objects.get(pk=1).input_token_price, 1)

    def test_update_overwrites_same_model(self):
        _import(_document(_record(id=1, input_token_price=1)))
        plan = _import(_document(_record(id=1, input_token_price=5)), update=True)
        self.assertEqual(len(plan.updates), 1)
        self.assertEqual(AIModel.objects.get(pk=1).input_token_price, 5)

    def test_conflicting_id_imports_nothing(self):
        _import(_document(_record(id=1, ai_model_name='model-a')))
        records = ai_model_transfer.parse_document(_document(
            _record(id=2, ai_model_name='model-b'),
            _record(id=1, ai_model_name='other-model'),
        ))
        plan = ai_model_transfer.plan_import(records)
        self.assertEqual(len(plan.conflicts), 1)
        with self.assertRaises(TransferError):
            ai_model_transfer.apply_plan(plan)
        self.assertFalse(AIModel.objects.filter(pk=2).exists())

    def test_record_without_id_matches_by_class_and_name(self):
        _import(_document(_record(id=7)))
        plan = _import(_document(_record(input_token_price=9)), update=True)
        self.assertEqual(plan.updates[0].target.id, 7)
        self.assertEqual(AIModel.objects.count(), 1)

    def test_record_without_id_is_created_with_local_id(self):
        _import(_document(_record(ai_model_name='new-model')))
        self.assertGreaterEqual(AIModel.objects.get(ai_model_name='new-model').id, LOCAL_ID_START)

    def test_unknown_model_class_is_disabled(self):
        plan = _import(_document(_record(id=3, ai_model_class='BEDROCK', enabled=True)))
        self.assertFalse(AIModel.objects.get(pk=3).enabled)
        self.assertEqual(len(plan.warnings), 1)

    def test_reads_dumpdata_format(self):
        fields = _record(created_at='2024-01-02T03:04:05Z')
        records = ai_model_transfer.parse_document([
            {'model': 'console.aimodel', 'pk': 11, 'fields': fields},
            {'model': 'console.prompt', 'pk': 1, 'fields': {}},
        ])
        ai_model_transfer.apply_plan(ai_model_transfer.plan_import(records))
        self.assertEqual(AIModel.objects.get(pk=11).ai_model_name, 'model-a')

    def test_rejects_unknown_fields_and_wrong_format(self):
        with self.assertRaises(TransferError):
            ai_model_transfer.parse_document(_document(_record(id=1, unknown=True)))
        with self.assertRaises(TransferError):
            ai_model_transfer.parse_document({'format': 'other', 'version': 1, 'models': []})

    def test_export_then_import_round_trip(self):
        _import(_document(_record(id=5, memo='メモ'), _record(id=6, ai_model_name='model-b')))
        document = ai_model_transfer.export_document()
        AIModel.objects.all().delete()
        _import(document)
        self.assertEqual(list(AIModel.objects.order_by('id').values_list('id', 'memo')), [(5, 'メモ'), (6, '')])

    def test_command_dry_run_changes_nothing(self):
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as f:
            json.dump(_document(_record(id=9)), f)
        try:
            out = StringIO()
            call_command('import_ai_models', f.name, '--dry-run', stdout=out)
            self.assertIn('追加: id 9', out.getvalue())
            self.assertFalse(AIModel.objects.exists())
            call_command('import_ai_models', f.name, stdout=StringIO())
            self.assertTrue(AIModel.objects.filter(pk=9).exists())
        finally:
            os.unlink(f.name)

    def test_command_fails_on_conflict(self):
        _import(_document(_record(id=1)))
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as f:
            json.dump(_document(_record(id=1, ai_model_name='other')), f)
        try:
            with self.assertRaises(CommandError):
                call_command('import_ai_models', f.name, stdout=StringIO())
        finally:
            os.unlink(f.name)


class AIModelOptionsTests(TestCase):
    def test_seed_options_are_valid(self):
        from console.ai_model_options import validate_options
        seed = json.loads(SEED_FILE.read_text(encoding='utf-8'))['models']
        for entry in seed:
            self.assertEqual(validate_options(entry['options']), [], entry['name'])

    def test_validate_options_reports_problems(self):
        from console.ai_model_options import validate_options
        self.assertEqual(validate_options(''), [])
        self.assertEqual(validate_options('{"temperature": false, "extra": {"top_k": 3}}'), [])
        self.assertTrue(validate_options('{broken'))
        self.assertTrue(validate_options('[]'))
        self.assertTrue(validate_options('{"temperature": "no"}'))
        self.assertTrue(validate_options('{"reasoning": {"effort_types": ["fast"]}}'))
        self.assertTrue(validate_options('{"reasoning": {"effort_types": ["low"], "default_effort": "high"}}'))
        self.assertTrue(validate_options('{"reasoning": {"effort_types": ["low"], "method": "other"}}'))

    def test_admin_form_rejects_invalid_options(self):
        from console.admin import AIModelAdminForm
        data = _record(options='{"reasoning": {"effort_types": []}}')
        data['model_card_url'] = ''
        data['consumption_credits_ft'] = ''
        form = AIModelAdminForm(data=data)
        self.assertFalse(form.is_valid())
        self.assertIn('options', form.errors)
        data['options'] = '{"reasoning": {"effort_types": ["low", "high"], "default_effort": "low"}}'
        self.assertTrue(AIModelAdminForm(data=data).is_valid(), AIModelAdminForm(data=data).errors)


LITELLM_FIXTURE = {
    'sample_spec': {'litellm_provider': 'openai', 'mode': 'chat'},
    'gpt-6-luna': {
        'litellm_provider': 'openai', 'mode': 'chat', 'input_cost_per_token': 1e-07, 'output_cost_per_token': 5e-07,
        'supports_reasoning': True, 'supports_none_reasoning_effort': True, 'supports_minimal_reasoning_effort': False,
        'supports_xhigh_reasoning_effort': True, 'supports_max_reasoning_effort': True, 'supports_vision': True,
        'supports_pdf_input': True, 'supports_web_search': True, 'supports_response_schema': True,
    },
    'gpt-4o': {
        'litellm_provider': 'openai', 'mode': 'chat', 'input_cost_per_token': 2.5e-06, 'output_cost_per_token': 1e-05,
        'supports_vision': True, 'deprecation_date': '2020-01-01', 'successor_model': 'gpt-6-luna',
    },
    'ft:gpt-4o': {'litellm_provider': 'openai', 'mode': 'chat'},
    'gpt-realtime': {'litellm_provider': 'openai', 'mode': 'realtime'},
    'o3-pro': {'litellm_provider': 'openai', 'mode': 'responses', 'supports_reasoning': True},
    'codex-mini': {'litellm_provider': 'openai', 'mode': 'responses'},
    'claude-opus-5-5': {
        'litellm_provider': 'anthropic', 'mode': 'chat', 'input_cost_per_token': 4e-06, 'output_cost_per_token': 2e-05,
        'supports_reasoning': True, 'supports_adaptive_thinking': True, 'supports_xhigh_reasoning_effort': True,
        'supports_max_reasoning_effort': True, 'supports_vision': True, 'supports_pdf_input': True,
        'supports_web_search': True, 'supports_response_schema': True, 'supports_native_structured_output': True,
    },
    'claude-sonnet-4-5-20250929': {
        'litellm_provider': 'anthropic', 'mode': 'chat', 'input_cost_per_token': 3e-06, 'output_cost_per_token': 1.5e-05,
        'supports_reasoning': True, 'supports_vision': True, 'supports_pdf_input': True, 'supports_web_search': True,
        'deprecation_date': '2099-11-30',
    },
    'gemini/gemini-3-flash-preview': {
        'litellm_provider': 'gemini', 'mode': 'chat', 'input_cost_per_token': 5e-07, 'output_cost_per_token': 3e-06,
        'supports_reasoning': True, 'supports_minimal_reasoning_effort': True, 'supports_vision': True,
        'supports_web_search': True, 'supports_response_schema': True,
    },
    'gemini/gemini-2.5-pro': {
        'litellm_provider': 'gemini', 'mode': 'chat', 'supports_reasoning': True,
        'supports_none_reasoning_effort': False, 'supports_response_schema': True,
    },
    'gemini/gemini-2.5-flash-image': {'litellm_provider': 'gemini', 'mode': 'image_generation', 'input_cost_per_token': 3e-07, 'output_cost_per_token': 3e-05},
    'gemini/imagen-4.0-generate-001': {'litellm_provider': 'gemini', 'mode': 'image_generation'},
    'vertex_ai/gemini-3-flash-preview': {'litellm_provider': 'vertex_ai-language-models', 'mode': 'chat'},
    'text-embedding-3-large': {'litellm_provider': 'openai', 'mode': 'embedding', 'input_cost_per_token': 1.3e-07, 'output_vector_size': 3072},
    'gpt-image-1.5': {'litellm_provider': 'openai', 'mode': 'image_generation', 'input_cost_per_token': 5e-06, 'output_cost_per_token': 1e-05, 'input_cost_per_image_token': 8e-06, 'output_cost_per_image_token': 3.2e-05, 'supports_vision': True},
    'gemini/gemma-3-27b-it': {'litellm_provider': 'gemini', 'mode': 'chat'},
    'gemini/gemini-2.5-pro-preview-tts': {'litellm_provider': 'gemini', 'mode': 'chat'},
    'dall-e-3': {'litellm_provider': 'openai', 'mode': 'image_generation'},
}


class LiteLLMCatalogTests(TestCase):
    def setUp(self):
        from console import litellm_catalog
        self.catalog = litellm_catalog
        self.models = {m.key: m for m in litellm_catalog.catalog_models(LITELLM_FIXTURE)}

    def _options(self, key):
        return json.loads(self.catalog.build_record(self.models[key])['options'] or '{}')

    def test_only_usable_models_are_listed(self):
        self.assertEqual(sorted(self.models), [
            'claude-opus-5-5', 'claude-sonnet-4-5-20250929', 'gemini/gemini-2.5-flash-image',
            'gemini/gemini-2.5-pro', 'gemini/gemini-3-flash-preview', 'gpt-4o', 'gpt-6-luna',
            'gpt-image-1.5', 'o3-pro', 'text-embedding-3-large',
        ])
        self.assertEqual(self.models['gemini/gemini-3-flash-preview'].ai_model_name, 'gemini-3-flash-preview')

    def test_openai_options(self):
        self.assertEqual(self._options('gpt-6-luna'), {
            'temperature': False, 'max_tokens': True,
            'reasoning': {'effort_types': ['none', 'low', 'medium', 'high', 'xhigh', 'max'], 'default_effort': 'none'},
            'web_search': True, 'structured_output': True,
        })
        self.assertEqual(self._options('gpt-4o'), {'temperature': True, 'max_tokens': True})

    def test_anthropic_options(self):
        self.assertEqual(self._options('claude-opus-5-5'), {
            'temperature': False, 'max_tokens': True,
            'reasoning': {'effort_types': ['low', 'medium', 'high', 'xhigh', 'max'], 'default_effort': 'low'},
            'web_search': True, 'structured_output': True,
        })
        options = self._options('claude-sonnet-4-5-20250929')
        self.assertEqual(options['reasoning']['method'], 'budget')
        self.assertNotIn('structured_output', options)

    def test_google_options(self):
        self.assertEqual(self._options('gemini/gemini-3-flash-preview')['reasoning'],
                         {'effort_types': ['minimal', 'low', 'medium', 'high'], 'default_effort': 'minimal'})
        self.assertFalse(self._options('gemini/gemini-3-flash-preview')['temperature'])
        self.assertEqual(self._options('gemini/gemini-2.5-pro')['reasoning'],
                         {'effort_types': ['low', 'medium', 'high'], 'default_effort': 'low'})

    def test_generated_options_are_valid(self):
        from console.ai_model_options import validate_options
        for key, model in self.models.items():
            self.assertEqual(validate_options(self.catalog.build_record(model)['options']), [], key)

    def test_record_values(self):
        record = self.catalog.build_record(self.models['gpt-6-luna'], name='GPT-6 Luna')
        self.assertEqual((record['name'], record['input_token_price'], record['output_token_price']), ('GPT-6 Luna', 0.1, 0.5))
        self.assertEqual(record['consumption_credits'], 1)
        self.assertTrue(record['support_image'] and record['support_pdf'])
        embedding = self.catalog.build_record(self.models['text-embedding-3-large'])
        self.assertEqual((embedding['ai_model_type'], embedding['dimensions'], embedding['consumption_credits']), ('EMBEDDING', 3072, 0))
        image = self.catalog.build_record(self.models['gpt-image-1.5'])
        self.assertEqual((image['ai_model_type'], image['consumption_credits'], image['support_image']), ('IMAGE', 16, False))
        self.assertEqual((image['input_token_price'], image['output_token_price']), (8, 32))


class LiteLLMModelsCommandTests(TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
        json.dump(LITELLM_FIXTURE, f)
        f.close()
        self.file = f.name
        self.addCleanup(os.unlink, f.name)

    def _run(self, *args):
        out = StringIO()
        call_command('litellm_models', *args, '--file', self.file, stdout=out)
        return out.getvalue()

    def test_list_hides_registered_and_retired(self):
        AIModel.objects.create(**_record(ai_model_class='OPENAI', ai_model_name='gpt-6-luna'))
        out = self._run('list')
        self.assertIn('claude-opus-5-5', out)
        self.assertNotIn('gpt-6-luna', out)
        self.assertNotIn('gpt-4o ', out)
        out = self._run('list', '--all', '--provider', 'openai')
        self.assertIn('登録済み', out)
        self.assertIn('提供終了 2020-01-01', out)
        self.assertNotIn('claude', out)

    def test_add_creates_models_with_local_ids(self):
        self._run('add', 'claude-opus-5-5', '--name', 'Claude Opus 5.5')
        model = AIModel.objects.get(ai_model_name='claude-opus-5-5')
        self.assertEqual((model.name, model.ai_model_class, model.input_token_price), ('Claude Opus 5.5', 'ANTHROPIC', 4))
        self.assertGreaterEqual(model.id, LOCAL_ID_START)
        self.assertEqual(json.loads(model.options)['reasoning']['default_effort'], 'low')
        out = self._run('add', 'claude-opus-5-5')
        self.assertIn('スキップ', out)
        self.assertEqual(AIModel.objects.filter(ai_model_name='claude-opus-5-5').count(), 1)

    def test_add_dry_run_and_unknown_key(self):
        self._run('add', 'gemini/gemini-3-flash-preview', '--dry-run')
        self.assertFalse(AIModel.objects.exists())
        with self.assertRaises(CommandError):
            self._run('add', 'vertex_ai/gemini-3-flash-preview')

    def test_check_reports_retirement_and_price_changes(self):
        AIModel.objects.create(**_record(ai_model_name='gpt-4o', input_token_price=2.5, output_token_price=10))
        AIModel.objects.create(**_record(ai_model_name='gpt-6-luna', input_token_price=0.2, output_token_price=0.5))
        AIModel.objects.create(**_record(ai_model_name='unknown-model'))
        AIModel.objects.create(**_record(ai_model_type='EMBEDDING', ai_model_name='text-embedding-3-large', input_token_price=0, output_token_price=0))
        out = self._run('check')
        self.assertIn('提供終了 2020-01-01（後継: gpt-6-luna）', out)
        self.assertIn('input_token_price: 0.2 -> 0.1', out)
        self.assertIn('unknown-model', out)
        self.assertIn('3 件に注意点があります', out)


class ChatLogIndexTests(TransactionTestCase):
    """チャット履歴の一覧（console/views/log.py の chat_index）。

    生成ログは別の接続（GenerationLogStore）で読むため、書いた行が見えるよう確定させる。
    """

    def setUp(self):
        import datetime
        import uuid

        from django.contrib.auth.models import User
        from django.db import connection
        from django.utils import timezone
        from guardian.shortcuts import assign_perm

        from accounts.utils import generate_user_hash
        from console.models import Prompt

        self.user = User.objects.create_user('owner', 'owner@example.com', 'x', first_name='太郎', last_name='山田')
        group = self.group = self.user.groups.get()
        self.prompt = Prompt.objects.create(group=group, name='p', identifier=uuid.uuid4(), system_message='s')
        assign_perm('console.view_prompt', group, self.prompt)
        user_key = generate_user_hash(self.user)
        now = timezone.now()
        for number, (key, params) in enumerate(((user_key, {'%company': '株式会社テスト'}), (user_key, {}), (None, {}))):
            at = now - datetime.timedelta(hours=number + 1)
            payload = {
                'prompt_identifier': str(self.prompt.identifier), 'generated_at': at.isoformat(), 'group_id': group.pk,
                'session_id': str(uuid.uuid4()), 'human_message': [f'質問{number}'], 'ai_message': ['回答'],
                'system_params': params,
            }
            if key:
                payload['user_key'] = key
            with connection.cursor() as cursor:
                cursor.execute(
                    'INSERT INTO generation_logs (prompt_identifier, generated_at, group_id, payload) VALUES (%s, %s, %s, %s::jsonb)',
                    [str(self.prompt.identifier), at, group.pk, json.dumps(payload)],
                )
        self.addCleanup(self._delete_logs)

    def _delete_logs(self):
        from django.db import connection

        # generation_logs はDjangoのモデルではないので、テストの後始末で消されない
        with connection.cursor() as cursor:
            cursor.execute('DELETE FROM generation_logs WHERE prompt_identifier = %s', [str(self.prompt.identifier)])
        self.client.force_login(self.user)

    def test_user_name_is_shown_with_and_without_system_params(self):
        from django.contrib.sessions.backends.db import SessionStore
        from django.test import RequestFactory

        from console.views import log

        request = RequestFactory().get(f'/chat_logs/{self.prompt.identifier}/')
        request.user = self.user
        request.session = SessionStore()
        captured = {}

        def render(request, template, context):
            captured.update(context)
            return None

        with mock.patch('accounts.utils.get_current_group', return_value=self.group), \
                mock.patch.object(log, 'render', side_effect=render):
            log.chat_index(request, self.prompt.identifier)
        rows = {item['description']: item['generated_user_name'] for item in captured['object_list']}
        self.assertEqual(rows, {'株式会社テスト': '山田 太郎', '質問1': '山田 太郎', '質問2': '（公開チャット）'})


class PromptFormTemplateFieldTests(TestCase):
    """「テンプレートとして使用する」は管理者（スーパーユーザー）にだけ表示する。"""

    def _form_fields(self, user):
        from types import SimpleNamespace

        from console.forms import PromptForm

        with mock.patch('console.forms.get_current_request', return_value=SimpleNamespace(user=user)):
            return PromptForm(group=user.groups.get()).fields

    def test_superuser_sees_template_field(self):
        from django.contrib.auth.models import User

        admin = User.objects.create_superuser('admin', 'admin@example.com', 'x')
        self.assertIn('is_template', self._form_fields(admin))

    def test_other_users_do_not_see_template_field(self):
        from django.contrib.auth.models import User

        User.objects.create_user('first', 'first@example.com', 'x')
        # 以前は2番目に作られたグループ（ID 2）だけに表示していた
        second = User.objects.create_user('second', 'second@example.com', 'x')
        self.assertNotIn('is_template', self._form_fields(second))


class TemplateCopyTests(TestCase):
    """テンプレートから作成したプロンプトは、テンプレート側のグループへの参照を引き継がない。"""

    def test_copy_drops_references_to_the_template_group(self):
        import uuid
        from types import SimpleNamespace

        from django.contrib.auth.models import User

        from console.models import KnowledgeStore, Prompt, Tool
        from console.views import prompt as prompt_views

        admin = User.objects.create_superuser('admin', 'admin@example.com', 'x')
        admin_group = admin.groups.get()
        store = KnowledgeStore.objects.create(group=admin_group, name='社内', identifier=uuid.uuid4())
        helper = Prompt.objects.create(group=admin_group, name='helper', identifier=uuid.uuid4(), system_message='h')
        template = Prompt.objects.create(
            group=admin_group, name='テンプレート', identifier=uuid.uuid4(), system_message='s',
            is_template=True, knowledge_store=store, allow_origins='https://admin.example.com',
        )
        Tool.objects.create(prompt=template, name='helper', description='d', invoke_prompt=helper)

        user = User.objects.create_user('user', 'user@example.com', 'x')
        user_group = user.groups.get()
        with mock.patch.object(prompt_views, 'get_current_group', return_value=user_group):
            prompt_views._copy_prompt(SimpleNamespace(user=user), Prompt.objects.get(pk=template.pk),
                                      prefix=False, from_template=True)

        copy = Prompt.objects.get(group=user_group)
        self.assertEqual(copy.system_message, 's')
        self.assertFalse(copy.is_template)
        self.assertIsNone(copy.knowledge_store)
        self.assertEqual(copy.allow_origins, '')
        self.assertIsNone(Tool.objects.get(prompt=copy).invoke_prompt)
        # テンプレート自体は変わらない
        template.refresh_from_db()
        self.assertEqual(template.knowledge_store, store)
