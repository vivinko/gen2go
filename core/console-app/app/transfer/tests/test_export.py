"""このアプリからのエクスポート（sources/oss.py・exporter.py・jobs.py・views.py）のテスト。データベースを使う。"""

import datetime
import io
import json
import uuid
from unittest import mock

from allauth.account.models import EmailAddress
from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.utils import generate_user_hash
from console.models import (
    AIModel, ChatAnalyticsDaily, Config, GroupMemberRole, GroupProfile, KnowledgeDocument, KnowledgeStore,
    OutputParam, Prompt, PromptExample, SearchEngine, Tool, ToolParam,
)
from transfer import format as fmt
from transfer import jobs
from transfer.exporter import ExportOptions, VectorRow, export_group
from transfer.models import DataTransferJob
from transfer.reader import ExportReader
from transfer.sources.oss import OssSource
from transfer.tests.helpers import FakeS3


def _ai_model(name, model_type='LLM', dimensions=0):
    return AIModel.objects.create(
        name=name, ai_model_type=model_type, ai_model_class='OPENAI', ai_model_name=name, dimensions=dimensions,
    )


class _GroupFixture(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner', 'owner@example.com', 'owner-password')
        EmailAddress.objects.create(user=self.owner, email='owner@example.com', verified=True, primary=True)
        self.group = self.owner.groups.get()
        self.profile = GroupProfile.objects.get(group=self.group)
        self.profile.name = '営業部'
        self.profile.company_name = '株式会社テスト'
        self.profile.charge_plan = GroupProfile.CHARGE_PLAN_PAID
        self.profile.save()

        self.member = User.objects.create_user('member', 'member@example.com', 'member-password')
        self.group.user_set.add(self.member)
        GroupMemberRole.objects.create(group=self.group, user=self.member, role='CHAT_ONLY')

        Config.objects.filter(group=self.group, config_key='openai_api_key').update(config_value='sk-secret')

        self.llm = _ai_model('gpt-test')
        self.embedding = _ai_model('embed-test', 'EMBEDDING', dimensions=3)
        self.engine = SearchEngine.objects.create(name='Tavily')

        self.store = KnowledgeStore.objects.create(
            group=self.group, name='社内規程', identifier=uuid.uuid4(), embedding_model=self.embedding,
            indexer_mode='llama-index', api_key='store-key',
        )
        self.prompt = Prompt.objects.create(
            group=self.group, name='問い合わせ', identifier=uuid.uuid4(), api_key='prompt-key',
            system_message='あなたは担当者です', use_model=self.llm, knowledge_store=self.store,
            search_engine=self.engine,
        )
        self.helper = Prompt.objects.create(
            group=self.group, name='補助', identifier=uuid.uuid4(), system_message='補助', use_model=self.llm,
        )
        self.store.image_recognize_prompt = self.helper
        self.store.save()
        Config.objects.filter(group=self.group, config_key='default_chat_prompt').update(config_value=str(self.prompt.identifier))
        PromptExample.objects.create(prompt=self.prompt, identifier=uuid.uuid4(), question='Q', answer='A')
        OutputParam.objects.create(prompt=self.prompt, param_key='title')
        tool = Tool.objects.create(prompt=self.prompt, name='call_helper', description='補助を呼ぶ', tool_type='PROMPT', invoke_prompt=self.helper)
        ToolParam.objects.create(tool=tool, param_key='q')

        self.pdf = KnowledgeDocument.objects.create(
            group=self.group, knowledge_store=self.store, identifier=uuid.uuid4(), status='SUCCESS',
            source_type='FILE', source='x.pdf', text_source='就業規則.pdf',
        )
        self.pdf.source = f'{self.pdf.identifier}.pdf'
        self.pdf.save()
        self.url = KnowledgeDocument.objects.create(
            group=self.group, knowledge_store=self.store, identifier=uuid.uuid4(), status='SUCCESS',
            source_type='URL', source='https://example.com/', text_source='Example',
        )
        self.deleted_doc = KnowledgeDocument.objects.create(
            group=self.group, knowledge_store=self.store, identifier=uuid.uuid4(), status='SUCCESS',
            source_type='TEXT', text_source='削除済み', deleted=True,
        )
        KnowledgeStore.objects.create(group=self.group, name='削除したストア', identifier=uuid.uuid4(), deleted=True)

        self.s3 = FakeS3({f'{self.store.identifier}/{self.pdf.identifier}/{self.pdf.source}': b'%PDF-test'})
        self.vector_rows = [
            VectorRow('n1', '本文1', {'knowledge_document_identifier': str(self.pdf.identifier)}, [0.5, 0.25, -1.0]),
            VectorRow('n2', '削除済みの文書', {'knowledge_document_identifier': str(self.deleted_doc.identifier)}, [1.0, 1.0, 1.0]),
            VectorRow('n3', 'メタデータなし', {}, [0.0, 0.0, 1.0]),
        ]

        now = timezone.now()
        self.member_key = generate_user_hash(self.member)
        self._insert_generation_log(self.prompt, now - datetime.timedelta(days=10), self.member_key, group_id=self.group.pk)
        self._insert_generation_log(self.prompt, now - datetime.timedelta(days=1), 'widget-user', group_id=None)
        other = User.objects.create_user('other', 'other@example.com', 'x')
        other_prompt = Prompt.objects.create(group=other.groups.get(), name='他', identifier=uuid.uuid4(), system_message='')
        self._insert_generation_log(other_prompt, now, 'x', group_id=other.groups.get().pk)
        self._insert_message(self.prompt, 's1', {'type': 'human', 'data': {'content': 'こんにちは'}})
        self._insert_message(self.prompt, 's1', {'type': 'ai', 'data': {'content': 'はい'}})
        self._insert_message(self.prompt, 's2', {'type': 'human', 'data': {'content': '別'}})
        self._insert_message(other_prompt, 's9', {'type': 'human', 'data': {'content': '他'}})
        ChatAnalyticsDaily.objects.create(
            group=self.group, date=datetime.date(2026, 12, 1), prompt_identifier=self.prompt.identifier,
            user_key=self.member_key, msg_count=3, turn_count=6,
        )

    def _insert_generation_log(self, prompt, generated_at, user_key, group_id):
        payload = {
            'prompt_identifier': str(prompt.identifier), 'generated_at': generated_at.isoformat(),
            'user_key': user_key, 'prompt_user_identifier': f'{prompt.identifier}_{user_key}',
            'group_id': group_id, 'answer': '回答',
        }
        with connection.cursor() as cur:
            cur.execute(
                'INSERT INTO generation_logs (prompt_identifier, generated_at, group_id, prompt_user_identifier, payload) '
                'VALUES (%s, %s, %s, %s, %s::jsonb)',
                [str(prompt.identifier), generated_at, group_id, payload['prompt_user_identifier'], json.dumps(payload)],
            )

    def _insert_message(self, prompt, session_id, message):
        with connection.cursor() as cur:
            cur.execute(
                'INSERT INTO message_histories (composite_key, prompt_identifier, session_id, message) VALUES (%s, %s, %s, %s)',
                [f'{prompt.identifier}::{session_id}', str(prompt.identifier), session_id, json.dumps(message)],
            )

    def export(self, **option_values):
        options = ExportOptions(**option_values)
        buffer = io.BytesIO()
        with mock.patch('transfer.sources.oss.get_s3_client', return_value=self.s3), \
                mock.patch('transfer.sources.oss.get_indexer_s3_bucket_name', return_value='bucket'), \
                mock.patch('transfer.sources.oss.OssSource.vectors', return_value=iter(self.vector_rows)):
            summary = export_group(OssSource(self.group, options), buffer, options, source_kind='oss')
        buffer.seek(0)
        return summary, ExportReader(buffer)


class OssExportTests(_GroupFixture):
    def test_group_excludes_saas_and_api_key_settings(self):
        _, reader = self.export()
        group = reader.group
        self.assertEqual(group['name'], '営業部')
        self.assertEqual(group['company_name'], '株式会社テスト')
        self.assertNotIn('charge_plan', group)
        self.assertNotIn('openai_api_key', group['configs'])
        self.assertEqual(group['configs']['default_chat_prompt'], str(self.prompt.identifier))
        self.assertEqual(group['configs']['save_generation_log'], '1')

    def test_users_with_members_and_without_password_hashes(self):
        _, reader = self.export()
        owner, member = reader.users
        self.assertEqual((owner['ref'], owner['is_owner'], owner['username']), ('u1', True, 'owner'))
        self.assertEqual(owner['emails'], [{'email': 'owner@example.com', 'verified': True, 'primary': True}])
        self.assertEqual((member['ref'], member['is_owner'], member['role']), ('u2', False, 'CHAT_ONLY'))
        self.assertEqual(member['source_user_key'], self.member_key)
        self.assertIsNone(owner['password'])
        self.assertIsNone(member['password'])

    def test_password_hashes_only_when_requested(self):
        _, reader = self.export(include_password_hashes=True)
        owner, member = reader.users
        # オーナーは移行先でログイン中のユーザーに対応づけるので、ハッシュは出さない
        self.assertIsNone(owner['password'])
        self.assertTrue(member['password'].startswith('pbkdf2_sha256$'))
        self.assertEqual(member['password'], User.objects.get(pk=self.member.pk).password)

    def test_owner_only(self):
        _, reader = self.export(include_members=False, include_password_hashes=True)
        self.assertEqual([u['username'] for u in reader.users], ['owner'])
        self.assertIsNone(reader.users[0]['password'])

    def test_prompts_use_identifiers_and_names(self):
        _, reader = self.export()
        prompts = {p['name']: p for p in reader.prompts}
        self.assertEqual(set(prompts), {'問い合わせ', '補助'})
        prompt = prompts['問い合わせ']
        self.assertEqual(prompt['identifier'], str(self.prompt.identifier))
        self.assertEqual(prompt['api_key'], 'prompt-key')
        self.assertEqual(prompt['use_model'], {'ai_model_class': 'OPENAI', 'ai_model_name': 'gpt-test', 'name': 'gpt-test'})
        self.assertIsNone(prompt['use_image_model'])
        self.assertEqual(prompt['knowledge_store'], str(self.store.identifier))
        self.assertEqual(prompt['search_engine'], {'name': 'Tavily'})
        self.assertNotIn('id', prompt)
        self.assertNotIn('group', prompt)
        self.assertEqual([e['question'] for e in prompt['examples']], ['Q'])
        self.assertEqual([p['param_key'] for p in prompt['output_params']], ['title'])
        tool = prompt['tools'][0]
        self.assertEqual(tool['invoke_prompt'], str(self.helper.identifier))
        self.assertEqual([p['param_key'] for p in tool['params']], ['q'])

    def test_knowledge_store_files_and_vectors(self):
        summary, reader = self.export()
        self.assertEqual(len(reader.stores), 1)  # 削除したストアは出さない
        store = reader.stores[0]
        self.assertEqual(store.folder, '社内規程')
        self.assertEqual(store.data['embedding_model']['dimensions'], 3)
        self.assertEqual(store.data['image_recognize_prompt'], str(self.helper.identifier))
        self.assertEqual(store.data['api_key'], 'store-key')
        documents = {d['identifier']: d for d in store.documents}
        self.assertNotIn(str(self.deleted_doc.identifier), documents)
        pdf = documents[str(self.pdf.identifier)]
        self.assertEqual(pdf['file'], 'knowledge_stores/社内規程/files/就業規則.pdf')
        self.assertEqual(pdf['object_key'], f'{self.store.identifier}/{self.pdf.identifier}/{self.pdf.source}')
        with store.open_file(pdf) as f:
            self.assertEqual(f.read(), b'%PDF-test')
        vectors = list(store.iter_vectors())
        self.assertEqual([v['node_id'] for v in vectors], ['n1', 'n3'])
        self.assertEqual(vectors[0]['embedding'], [0.5, 0.25, -1.0])
        self.assertEqual(summary['warnings'], [])

    def test_file_at_legacy_location(self):
        # 以前の登録方法では、元のファイルを <ストア>/<ジョブID>/<source> に置いていた
        job_id = uuid.uuid4()
        KnowledgeDocument.objects.filter(pk=self.pdf.pk).update(job_id=job_id)
        self.s3.objects.clear()
        self.s3.objects[f'{self.store.identifier}/{job_id}/{self.pdf.source}'] = b'%PDF-legacy'
        summary, reader = self.export()
        self.assertEqual(summary['warnings'], [])
        pdf = next(d for d in reader.stores[0].documents if d['identifier'] == str(self.pdf.identifier))
        with reader.stores[0].open_file(pdf) as f:
            self.assertEqual(f.read(), b'%PDF-legacy')

    def test_missing_file_becomes_warning(self):
        self.s3.objects.clear()
        summary, reader = self.export()
        self.assertEqual(len(summary['warnings']), 1)
        pdf = next(d for d in reader.stores[0].documents if d['identifier'] == str(self.pdf.identifier))
        self.assertIsNone(pdf['file'])

    def test_vectors_skipped_for_other_indexer_mode(self):
        self.store.indexer_mode = 'langchain'
        self.store.save()
        summary, reader = self.export()
        self.assertFalse(reader.stores[0].data['has_vectors'])
        self.assertIn('langchain', summary['warnings'][0])

    def test_vectors_option_off(self):
        summary, reader = self.export(include_vectors=False)
        self.assertFalse(reader.stores[0].data['has_vectors'])
        self.assertEqual(summary['counts']['vectors'], 0)

    def test_logs(self):
        summary, reader = self.export()
        logs = list(reader.iter_generation_logs())
        self.assertEqual([log['user_key'] for log in logs], [self.member_key, 'widget-user'])
        sessions = list(reader.iter_message_histories())
        self.assertEqual([(s['session_id'], len(s['messages'])) for s in sessions], [('s1', 2), ('s2', 1)])
        self.assertEqual(sessions[0]['messages'][0]['data']['content'], 'こんにちは')
        analytics = list(reader.iter_chat_analytics_daily())
        self.assertEqual(analytics[0]['msg_count'], 3)
        self.assertEqual(analytics[0]['user_key'], self.member_key)
        self.assertEqual(summary['counts']['generation_logs'], 2)

    def test_logs_since_and_logs_off(self):
        _, reader = self.export(logs_since=timezone.now() - datetime.timedelta(days=3))
        self.assertEqual([log['user_key'] for log in reader.iter_generation_logs()], ['widget-user'])
        self.assertEqual(list(reader.iter_chat_analytics_daily()), [])
        self.assertEqual(len(list(reader.iter_message_histories())), 2)
        summary, reader = self.export(include_logs=False)
        self.assertEqual(list(reader.iter_generation_logs()), [])
        self.assertEqual(summary['counts']['message_histories'], 0)


@override_settings(TRANSFER_EXPORT_RETENTION_DAYS=7, TRANSFER_WORK_DIR='')
class ExportJobTests(_GroupFixture):
    def _run(self, job):
        with mock.patch('transfer.sources.oss.get_s3_client', return_value=self.s3), \
                mock.patch('transfer.sources.oss.get_indexer_s3_bucket_name', return_value='bucket'), \
                mock.patch('transfer.sources.oss.OssSource.vectors', return_value=iter(self.vector_rows)), \
                mock.patch('transfer.jobs.get_s3_client', return_value=self.s3), \
                mock.patch('transfer.jobs.get_indexer_s3_bucket_name', return_value='bucket'):
            claimed = jobs.claim_next_job()
            self.assertEqual(claimed.pk, job.pk)
            jobs.run_job(claimed)
        job.refresh_from_db()
        return job

    def test_export_job_uploads_zip(self):
        job = DataTransferJob.objects.create(kind='export', group=self.group, requested_by=self.owner, options={'include_vectors': True})
        job = self._run(job)
        self.assertEqual(job.status, DataTransferJob.STATUS_SUCCEEDED, job.error)
        self.assertEqual(job.object_key, f'exports/{self.group.pk}/{job.identifier}.zip')
        self.assertTrue(job.file_name.startswith('gen2go-export-営業部-'))
        data = self.s3.uploaded[job.object_key]
        self.assertEqual(job.size, len(data))
        self.assertEqual(job.result['counts']['prompts'], 2)
        self.assertAlmostEqual((job.expires_at - job.finished_at).days, 7)
        with ExportReader(io.BytesIO(data)) as reader:
            self.assertEqual(reader.manifest['options']['include_vectors'], True)

    def test_job_fails_when_requester_is_not_owner(self):
        job = DataTransferJob.objects.create(kind='export', group=self.group, requested_by=self.member)
        job = self._run(job)
        self.assertEqual(job.status, DataTransferJob.STATUS_FAILED)
        self.assertIn('権限がありません', job.error)

    def test_superuser_creator_can_export(self):
        admin = User.objects.create_superuser('admin', 'admin@example.com', 'admin-password')
        self.group.user_set.add(admin)
        GroupMemberRole.objects.create(group=self.group, user=admin, role='CREATOR')
        job = DataTransferJob.objects.create(kind='export', group=self.group, requested_by=admin, options={'include_members': True})
        job = self._run(job)
        self.assertEqual(job.status, DataTransferJob.STATUS_SUCCEEDED, job.error)
        with ExportReader(io.BytesIO(self.s3.uploaded[job.object_key])) as reader:
            owners = [user['username'] for user in reader.users if user['is_owner']]
        # 実行したのがスーパーユーザーでも、オーナーはグループのオーナーのまま
        self.assertEqual(owners, ['owner'])

    def test_unexpected_error_hides_details(self):
        job = DataTransferJob.objects.create(kind='export', group=self.group, requested_by=self.owner)
        with mock.patch('transfer.jobs.export_group', side_effect=RuntimeError('secret detail')):
            job = self._run(job)
        self.assertEqual(job.status, DataTransferJob.STATUS_FAILED)
        self.assertNotIn('secret detail', job.error)

    def test_expire_old_exports(self):
        old = DataTransferJob.objects.create(
            kind='export', group=self.group, requested_by=self.owner, status='succeeded',
            object_key='exports/1/old.zip', expires_at=timezone.now() - datetime.timedelta(minutes=1),
        )
        fresh = DataTransferJob.objects.create(
            kind='export', group=self.group, requested_by=self.owner, status='succeeded',
            object_key='exports/1/new.zip', expires_at=timezone.now() + datetime.timedelta(days=1),
        )
        with mock.patch('transfer.jobs.get_s3_client', return_value=self.s3), \
                mock.patch('transfer.jobs.get_indexer_s3_bucket_name', return_value='bucket'):
            self.assertEqual(jobs.expire_old_exports(), 1)
        self.assertEqual(self.s3.deleted, ['exports/1/old.zip'])
        old.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual((old.status, old.object_key), ('expired', ''))
        self.assertEqual(fresh.status, 'succeeded')

    def test_fail_stale_jobs(self):
        stale = DataTransferJob.objects.create(
            kind='export', group=self.group, requested_by=self.owner, status='running',
            heartbeat_at=timezone.now() - datetime.timedelta(hours=1),
        )
        alive = DataTransferJob.objects.create(
            kind='export', group=self.group, requested_by=self.owner, status='running', heartbeat_at=timezone.now(),
        )
        self.assertEqual(jobs.fail_stale_jobs(), 1)
        stale.refresh_from_db()
        alive.refresh_from_db()
        self.assertEqual((stale.status, alive.status), ('failed', 'running'))


# テストでは collectstatic をしないので、静的ファイルの一覧（manifest）を使わない設定にする
_PLAIN_STATIC = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}


@override_settings(STORAGES=_PLAIN_STATIC)
class ExportViewTests(_GroupFixture):
    def test_owner_can_start_export_once(self):
        self.client.force_login(self.owner)
        url = reverse('group_export', urlconf='console.urls')
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url, {'include_members': 'on', 'include_password_hashes': 'on', 'include_logs': 'on', 'logs_since': '2026-12-01'})
        self.assertEqual(response.status_code, 302)
        job = DataTransferJob.objects.get()
        self.assertEqual(job.requested_by, self.owner)
        self.assertEqual(job.group, self.group)
        self.assertEqual(job.options['include_password_hashes'], True)
        self.assertEqual(job.options['include_vectors'], False)
        self.assertTrue(job.options['logs_since'].startswith('2026-12-01T00:00:00'))
        self.client.post(url, {'include_members': 'on'})
        self.assertEqual(DataTransferJob.objects.count(), 1)

    def test_page_shows_group_display_name(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse('group_export', urlconf='console.urls'))
        self.assertContains(response, 'グループ「株式会社テスト」をエクスポート')

    def test_password_hashes_need_members(self):
        self.client.force_login(self.owner)
        self.client.post(reverse('group_export', urlconf='console.urls'), {'include_password_hashes': 'on'})
        self.assertFalse(DataTransferJob.objects.get().options['include_password_hashes'])

    def test_member_cannot_open_export(self):
        self.client.force_login(self.member)
        # メンバーの既定のグループは自分のグループなので、対象のグループに切り替えた状態を作る
        with mock.patch('transfer.views.get_current_group', return_value=self.group):
            self.assertEqual(self.client.get(reverse('group_export', urlconf='console.urls')).status_code, 403)

    def _superuser(self, role):
        admin = User.objects.create_superuser('admin', 'admin@example.com', 'admin-password')
        self.group.user_set.add(admin)
        if role:
            GroupMemberRole.objects.create(group=self.group, user=admin, role=role)
        self.client.force_login(admin)
        return admin

    def _get_as_member(self, name):
        with mock.patch('transfer.views.get_current_group', return_value=self.group), \
                mock.patch('console.context_processors.get_current_group', return_value=self.group):
            return self.client.get(reverse(name, urlconf='console.urls'))

    def test_superuser_creator_can_export(self):
        admin = self._superuser('CREATOR')
        response = self._get_as_member('group_export')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'グループ「株式会社テスト」をエクスポート')
        self.assertNotContains(response, reverse('group_import', urlconf='console.urls'))
        with mock.patch('transfer.views.get_current_group', return_value=self.group):
            self.client.post(reverse('group_export', urlconf='console.urls'), {'include_members': 'on', 'include_password_hashes': 'on'})
        job = DataTransferJob.objects.get()
        self.assertEqual((job.group, job.requested_by), (self.group, admin))
        self.assertTrue(job.options['include_password_hashes'])

    def test_superuser_without_role_row_counts_as_creator(self):
        self._superuser(None)
        self.assertEqual(self._get_as_member('group_export').status_code, 200)

    def test_superuser_chat_user_cannot_export(self):
        self._superuser('CHAT_ONLY')
        self.assertEqual(self._get_as_member('group_export').status_code, 403)

    def test_creator_who_is_not_superuser_cannot_export(self):
        GroupMemberRole.objects.filter(user=self.member).update(role='CREATOR')
        self.client.force_login(self.member)
        self.assertEqual(self._get_as_member('group_export').status_code, 403)

    def test_superuser_outside_the_group_cannot_export(self):
        admin = User.objects.create_superuser('admin', 'admin@example.com', 'admin-password')
        self.client.force_login(admin)
        self.assertEqual(self._get_as_member('group_export').status_code, 403)

    def test_superuser_creator_cannot_import(self):
        self._superuser('CREATOR')
        self.assertEqual(self._get_as_member('group_import').status_code, 403)

    def test_download_only_for_requester(self):
        job = DataTransferJob.objects.create(
            kind='export', group=self.group, requested_by=self.owner, status='succeeded',
            object_key='exports/x.zip', file_name='gen2go-export-営業部.zip', size=4,
        )
        self.s3.objects['exports/x.zip'] = b'PK..'
        self.client.force_login(self.owner)
        with mock.patch('transfer.views.get_s3_client', return_value=self.s3), \
                mock.patch('transfer.views.get_indexer_s3_bucket_name', return_value='bucket'):
            response = self.client.get(reverse('group_export_download', args=[job.identifier], urlconf='console.urls'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'PK..')
        self.assertIn("filename*=utf-8''gen2go-export-", response['Content-Disposition'])
        self.client.force_login(self.member)
        with mock.patch('transfer.views.get_current_group', return_value=self.group):
            response = self.client.get(reverse('group_export_download', args=[job.identifier], urlconf='console.urls'))
        self.assertEqual(response.status_code, 403)
