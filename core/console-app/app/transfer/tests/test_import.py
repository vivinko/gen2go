"""インポート（importer.py・jobs.py・views.py）のテスト。データベースを使う。

エクスポートのテストと同じデータを作ってZIPに書き出し、別のユーザーのグループに取り込む。
"""

import io
import json
import uuid
from unittest import mock

from allauth.account.models import EmailAddress
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from guardian.shortcuts import get_objects_for_group

from console.models import (
    AIModel, Config, GroupMemberRole, GroupProfile, KnowledgeDocument, KnowledgeStore, Prompt, Tool, UserConfig,
)
from transfer import jobs
from transfer.exporter import ExportOptions, export_group
from transfer.importer import GroupImporter
from transfer.models import DataTransferJob
from transfer.reader import ExportReader
from transfer.sources.oss import OssSource
from transfer.tests.helpers import FakeS3, VectorDatabaseMixin
from transfer.tests.test_export import _GroupFixture, _PLAIN_STATIC


class _ImportFixture(_GroupFixture):
    def setUp(self):
        super().setUp()
        self.target_owner = User.objects.create_user('newowner', 'newowner@example.com', 'x')
        self.target_group = self.target_owner.groups.get()

    def zip_bytes(self, **option_values):
        options = ExportOptions(**option_values)
        buffer = io.BytesIO()
        with mock.patch('transfer.sources.oss.get_s3_client', return_value=self.s3), \
                mock.patch('transfer.sources.oss.get_indexer_s3_bucket_name', return_value='bucket'), \
                mock.patch('transfer.sources.oss.OssSource.vectors', return_value=iter(self.vector_rows)):
            export_group(OssSource(self.group, options), buffer, options, source_kind='oss')
        return buffer.getvalue()

    def remove_source_data(self):
        """エクスポート元の環境にあったデータを消し、別の環境に取り込む状況を作る。"""
        Prompt.objects.filter(group=self.group).delete()
        KnowledgeStore._base_manager.filter(group=self.group).delete()
        # ユーザーを消すと、そのユーザーのグループが参照したまま残るので、別人にしておく
        User.objects.filter(pk=self.member.pk).update(username='gone', email='gone@example.com')

    def run_import(self, data, *, smtp=False):
        with ExportReader(io.BytesIO(data)) as reader:
            return GroupImporter(reader, self.target_group, self.target_owner, smtp_enabled=smtp).run()


class ImporterTests(_ImportFixture):
    def test_fresh_environment_keeps_identifiers_and_references(self):
        data = self.zip_bytes()
        old_prompt, old_helper, old_store = str(self.prompt.identifier), str(self.helper.identifier), str(self.store.identifier)
        old_pdf = str(self.pdf.identifier)
        self.remove_source_data()
        result = self.run_import(data)

        prompt = Prompt.objects.get(identifier=old_prompt)
        helper = Prompt.objects.get(identifier=old_helper)
        store = KnowledgeStore.objects.get(identifier=old_store)
        self.assertEqual(prompt.group, self.target_group)
        self.assertEqual(prompt.api_key, 'prompt-key')
        self.assertEqual(prompt.use_model, self.llm)
        self.assertEqual(prompt.knowledge_store, store)
        self.assertEqual(prompt.search_engine, self.engine)
        self.assertEqual(Tool.objects.get(prompt=prompt).invoke_prompt, helper)
        self.assertEqual(prompt.promptexample_set.count(), 1)
        self.assertEqual(prompt.outputparam_set.count(), 1)
        self.assertEqual(Tool.objects.get(prompt=prompt).toolparam_set.count(), 1)
        self.assertEqual(store.image_recognize_prompt, helper)
        self.assertEqual(store.embedding_model, self.embedding)
        self.assertEqual(store.api_key, 'store-key')
        self.assertEqual(
            set(KnowledgeDocument.objects.filter(knowledge_store=store).values_list('identifier', flat=True)),
            {uuid.UUID(old_pdf), self.url.identifier},
        )
        self.assertEqual(result.stores_to_rebuild, [])
        self.assertEqual(result.prompt_ids[old_prompt], old_prompt)

        # 作成日時は移行元の値
        self.assertEqual(prompt.created_at, self.prompt.created_at)

        # 画面から見えるように、グループに権限が付いている
        self.assertIn(prompt, get_objects_for_group(self.target_group, 'console.view_prompt'))
        self.assertIn(store, get_objects_for_group(self.target_group, 'console.change_knowledgestore'))
        self.assertEqual(get_objects_for_group(self.target_group, 'console.delete_knowledgedocument').count(), 2)

    def test_stores_are_created_in_source_order(self):
        # フォルダ名の順（English < 社内規程）とは逆に、社内規程の方が先に作られている
        KnowledgeStore.objects.create(group=self.group, name='English', identifier=uuid.uuid4(), embedding_model=self.embedding)
        data = self.zip_bytes()
        self.remove_source_data()
        self.run_import(data)
        names = list(KnowledgeStore.objects.filter(group=self.target_group).order_by('id').values_list('name', flat=True))
        self.assertEqual(names, ['社内規程', 'English'])

    def test_group_profile_and_configs(self):
        Config.objects.filter(group=self.target_group, config_key='openai_api_key').update(config_value='sk-target')
        data = self.zip_bytes()
        self.remove_source_data()
        self.run_import(data)
        profile = GroupProfile.objects.get(group=self.target_group)
        self.assertEqual((profile.name, profile.company_name), ('営業部', '株式会社テスト'))
        self.assertEqual(profile.owner_user, self.target_owner)
        self.assertEqual(profile.charge_plan, GroupProfile.CHARGE_PLAN_NO_CHARGE_PLAN)
        configs = dict(Config.objects.filter(group=self.target_group).values_list('config_key', 'config_value'))
        self.assertEqual(configs['default_chat_prompt'], str(self.prompt.identifier))
        self.assertEqual(configs['openai_api_key'], 'sk-target')  # 取り込み先の値のまま

    def test_same_environment_issues_new_identifiers(self):
        data = self.zip_bytes()
        result = self.run_import(data)
        new_prompt_id = result.prompt_ids[str(self.prompt.identifier)]
        self.assertNotEqual(new_prompt_id, str(self.prompt.identifier))
        prompt = Prompt.objects.get(identifier=new_prompt_id)
        new_store_id = result.store_ids[str(self.store.identifier)]
        self.assertEqual(str(prompt.knowledge_store.identifier), new_store_id)
        new_helper = Prompt.objects.get(identifier=result.prompt_ids[str(self.helper.identifier)])
        self.assertEqual(Tool.objects.get(prompt=prompt).invoke_prompt, new_helper)
        self.assertEqual(KnowledgeStore.objects.get(identifier=new_store_id).image_recognize_prompt, new_helper)
        configs = dict(Config.objects.filter(group=self.target_group).values_list('config_key', 'config_value'))
        self.assertEqual(configs['default_chat_prompt'], new_prompt_id)
        self.assertTrue(any('識別子は既に使われていた' in a for a in result.actions))
        # 元のグループのデータは変わらない
        self.assertEqual(Prompt.objects.get(pk=self.prompt.pk).group, self.group)

    def test_existing_member_is_added_without_changes(self):
        data = self.zip_bytes(include_password_hashes=True)
        self.member.set_password('kept-password')
        self.member.save()
        self.run_import(data)
        member = User.objects.get(pk=self.member.pk)
        self.assertTrue(member.check_password('kept-password'))
        self.assertIn(self.target_group, member.groups.all())
        self.assertEqual(GroupMemberRole.objects.get(group=self.target_group, user=member).role, 'CHAT_ONLY')
        self.assertIn(self.target_group, self.target_owner.groups.all())

    def test_new_member_with_password_hash(self):
        data = self.zip_bytes(include_password_hashes=True)
        self.remove_source_data()
        result = self.run_import(data)
        member = User.objects.get(email='member@example.com')
        self.assertTrue(member.check_password('member-password'))
        self.assertEqual(result.initial_passwords, [])
        self.assertEqual(result.password_reset_user_ids, [])
        self.assertIn(self.target_group, member.groups.all())
        self.assertEqual(GroupMemberRole.objects.get(group=self.target_group, user=member).role, 'CHAT_ONLY')
        # 新しいユーザーにも、自分のグループが作られる（このアプリの通常のユーザーと同じ）
        self.assertTrue(GroupProfile.objects.filter(owner_user=member).exists())
        self.assertIn(result.users_by_source_key[self.member_key], [member])

    def test_new_member_without_hash_and_smtp_gets_initial_password(self):
        data = self.zip_bytes()
        self.remove_source_data()
        result = self.run_import(data)
        member = User.objects.get(email='member@example.com')
        (username, password), = result.initial_passwords
        self.assertEqual(username, member.username)
        self.assertTrue(member.check_password(password))

    def test_new_member_without_hash_with_smtp_needs_reset(self):
        data = self.zip_bytes()
        self.remove_source_data()
        result = self.run_import(data, smtp=True)
        member = User.objects.get(email='member@example.com')
        self.assertFalse(member.has_usable_password())
        self.assertEqual(result.password_reset_user_ids, [member.pk])
        self.assertEqual(result.initial_passwords, [])

    def test_username_conflict_gets_suffix(self):
        data = self.zip_bytes()
        self.remove_source_data()
        User.objects.create_user('member', 'someone-else@example.com', 'x')
        self.run_import(data)
        self.assertEqual(User.objects.get(email='member@example.com').username, 'member_2')

    def test_missing_models_fall_back_and_are_reported(self):
        data = self.zip_bytes()
        self.remove_source_data()
        AIModel.objects.filter(pk__in=[self.llm.pk, self.embedding.pk]).update(enabled=False)
        fallback_llm = AIModel.objects.create(name='other', ai_model_type='LLM', ai_model_class='ANTHROPIC', ai_model_name='claude-x')
        fallback_embedding = AIModel.objects.create(name='e2', ai_model_type='EMBEDDING', ai_model_class='OPENAI', ai_model_name='e2', dimensions=8)
        result = self.run_import(data)
        prompt = Prompt.objects.get(identifier=self.prompt.identifier)
        self.assertEqual(prompt.use_model.ai_model_type, 'LLM')
        self.assertTrue(prompt.use_model.enabled)
        store = KnowledgeStore.objects.get(identifier=self.store.identifier)
        self.assertTrue(store.embedding_model.enabled)
        self.assertEqual(result.stores_to_rebuild, [str(self.store.identifier)])
        self.assertTrue(any('gpt-test' in a for a in result.actions))
        self.assertTrue(any('embed-test' in a for a in result.actions))
        del fallback_llm, fallback_embedding

    def test_preview_does_not_write(self):
        data = self.zip_bytes()
        before = (Prompt.objects.count(), User.objects.count())
        with ExportReader(io.BytesIO(data)) as reader:
            preview = GroupImporter(reader, self.target_group, self.target_owner, smtp_enabled=False).preview()
        self.assertEqual((Prompt.objects.count(), User.objects.count()), before)
        self.assertEqual([u['action'] for u in preview['users']], ['owner', 'existing'])
        self.assertEqual(preview['group_name'], '株式会社テスト')
        self.assertEqual(preview['counts']['prompts'], 2)

    def test_preview_group_name_falls_back_to_owner(self):
        GroupProfile.objects.filter(pk=self.profile.pk).update(company_name='')
        with ExportReader(io.BytesIO(self.zip_bytes())) as reader:
            preview = GroupImporter(reader, self.target_group, self.target_owner, smtp_enabled=False).preview()
        self.assertEqual(preview['group_name'], 'owner のグループ')

    def test_failure_rolls_back(self):
        data = self.zip_bytes()
        self.remove_source_data()
        before = (Prompt.objects.count(), KnowledgeStore._base_manager.count(), User.objects.count())
        with mock.patch.object(GroupImporter, '_link_references', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.run_import(data)
        self.assertEqual((Prompt.objects.count(), KnowledgeStore._base_manager.count(), User.objects.count()), before)


@override_settings(STORAGES=_PLAIN_STATIC, TRANSFER_IMPORT_MAX_SIZE=100 * 1024 * 1024, EMAIL_HOST='')
class ImportFlowTests(VectorDatabaseMixin, _ImportFixture):
    """アップロード → 検証 → 確認 → 取り込み を、画面とワーカーの処理で通す。"""

    def setUp(self):
        super().setUp()
        self.patches = [
            mock.patch('transfer.views.get_s3_client', return_value=self.s3),
            mock.patch('transfer.views.get_indexer_s3_bucket_name', return_value='bucket'),
            mock.patch('transfer.jobs.get_s3_client', return_value=self.s3),
            mock.patch('transfer.jobs.get_indexer_s3_bucket_name', return_value='bucket'),
            mock.patch('transfer.views.IMPORT_PART_SIZE', 1024),
            mock.patch('transfer.knowledge._default_enqueue', return_value=True),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.client.force_login(self.target_owner)

    def link(self, name, *args):
        return reverse(name, args=args, urlconf='console.urls')

    def upload(self, data):
        response = self.client.post(self.link('group_import_upload_start'), json.dumps({'name': 'export.zip', 'size': len(data)}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        identifier = response.json()['id']
        for number, start in enumerate(range(0, len(data), 1024), start=1):
            response = self.client.post(f'{self.link("group_import_upload_part", identifier)}?part={number}',
                                        data[start:start + 1024], content_type='application/octet-stream')
            self.assertEqual(response.status_code, 200, response.content)
        response = self.client.post(self.link('group_import_upload_complete', identifier), '{}', content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        return DataTransferJob.objects.get(identifier=identifier)

    def work(self):
        job = jobs.claim_next_job()
        jobs.run_job(job)
        job.refresh_from_db()
        return job

    def test_full_flow(self):
        data = self.zip_bytes()
        self.remove_source_data()
        job = self.upload(data)
        self.assertEqual(job.status, 'pending')
        self.assertEqual(self.s3.objects[job.object_key], data)

        job = self.work()
        self.assertEqual(job.status, 'confirm', job.error)
        self.assertEqual(job.result['preview']['users'][1]['action'], 'create')
        page = self.client.get(self.link('group_import_detail', job.identifier))
        self.assertContains(page, '取り込む')

        self.client.post(self.link('group_import_confirm', job.identifier))
        job = self.work()
        self.assertEqual(job.status, 'succeeded', job.error)
        self.assertEqual(job.result['counts']['prompts'], 2)
        self.assertEqual(job.result['counts']['vectors'], 1)
        self.assertEqual(job.result['counts']['knowledge_files'], 1)
        self.assertEqual(job.progress['stage'], 'done')
        self.assertEqual(job.object_key, '')
        self.assertTrue(Prompt.objects.filter(identifier=self.prompt.identifier, group=self.target_group).exists())

        # 初期パスワードは一度だけ表示する
        page = self.client.get(self.link('group_import_detail', job.identifier))
        member = User.objects.get(email='member@example.com')
        self.assertContains(page, member.username)
        self.assertContains(page, '今回だけ')
        page = self.client.get(self.link('group_import_detail', job.identifier))
        self.assertNotContains(page, '今回だけ')
        self.assertContains(page, '表示済み')

    def test_bad_zip_fails_validation(self):
        job = self.upload(b'not a zip file' * 10)
        job = self.work()
        self.assertEqual(job.status, 'failed')
        self.assertIn('ZIPファイルとして読めません', job.error)

    def test_cancel_removes_upload(self):
        job = self.upload(self.zip_bytes())
        job = self.work()
        key = job.object_key
        self.client.post(self.link('group_import_cancel', job.identifier))
        job.refresh_from_db()
        self.assertEqual(job.status, 'cancelled')
        self.assertNotIn(key, self.s3.objects)

    def test_only_one_active_import(self):
        self.upload(self.zip_bytes())
        response = self.client.post(self.link('group_import_upload_start'), json.dumps({'name': 'b.zip', 'size': 10}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 409)

    def test_part_order_and_size_are_checked(self):
        response = self.client.post(self.link('group_import_upload_start'), json.dumps({'name': 'a.zip', 'size': 2000}),
                                    content_type='application/json')
        identifier = response.json()['id']
        response = self.client.post(f'{self.link("group_import_upload_part", identifier)}?part=2', b'x' * 10,
                                    content_type='application/octet-stream')
        self.assertEqual(response.status_code, 400)
        response = self.client.post(f'{self.link("group_import_upload_part", identifier)}?part=1', b'x' * 1025,
                                    content_type='application/octet-stream')
        self.assertEqual(response.status_code, 400)
        response = self.client.post(self.link('group_import_upload_complete', identifier), '{}', content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_too_large_upload_is_rejected(self):
        response = self.client.post(self.link('group_import_upload_start'), json.dumps({'name': 'a.zip', 'size': 200 * 1024 * 1024}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_member_cannot_import(self):
        self.client.force_login(self.member)
        with mock.patch('transfer.views.get_current_group', return_value=self.group):
            response = self.client.get(self.link('group_import'))
        self.assertEqual(response.status_code, 403)

    def test_password_reset_mail(self):
        data = self.zip_bytes()
        self.remove_source_data()
        job = DataTransferJob.objects.create(kind='import', group=self.target_group, requested_by=self.target_owner,
                                             status='pending', options={'phase': 'import'}, object_key='imports/x.zip')
        self.s3.objects['imports/x.zip'] = data
        with override_settings(EMAIL_HOST='smtp.example.com', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'):
            job = self.work()
            self.assertEqual(len(job.result['password_reset_user_ids']), 1)
            from django.core import mail
            self.client.post(self.link('group_import_password_reset', job.identifier))
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(mail.outbox[0].to, ['member@example.com'])
            self.client.post(self.link('group_import_password_reset', job.identifier))
            self.assertEqual(len(mail.outbox), 1)
