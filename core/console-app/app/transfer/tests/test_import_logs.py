"""インポートした、ログ（logs.py）の取り込みのテスト。データベースを使う。"""

import datetime
import io
import json
import zipfile

from django.contrib.auth.models import User
from django.db import connection
from django.utils import timezone

from accounts.utils import generate_user_hash
from console.models import AIModel, ChatAnalyticsDaily, SearchEngine
from transfer import format as fmt
from transfer.logs import LogImporter
from transfer.reader import ExportReader
from transfer.tests.test_import import _ImportFixture


class LogImportTests(_ImportFixture):
    def setUp(self):
        super().setUp()
        self.owner_key = generate_user_hash(self.owner)
        self.log_time = timezone.now() - datetime.timedelta(days=5)
        payload = {
            'prompt_identifier': str(self.prompt.identifier), 'generated_at': self.log_time.isoformat(),
            'user_key': self.owner_key, 'prompt_user_identifier': f'{self.prompt.identifier}_{self.owner_key}',
            'group_id': self.group.pk, 'session_id': 's1', 'lookup_key': 'job-1',
            'use_model_id': self.llm.pk, 'search_engine_id': self.engine.pk,
            'knowledge_store_identifier': str(self.store.identifier),
            'context': [{
                'page_content': '本文', 'knowledge_store_identifier': str(self.store.identifier),
                'knowledge_document_identifier': str(self.pdf.identifier), 'ref_doc_id': f'{self.pdf.identifier}_1',
                'file_name': f'{self.pdf.identifier}.pdf',
            }],
        }
        with connection.cursor() as cur:
            cur.execute(
                'INSERT INTO generation_logs (prompt_identifier, generated_at, lookup_key, group_id, prompt_user_identifier, payload) '
                'VALUES (%s, %s, %s, %s, %s, %s::jsonb)',
                [str(self.prompt.identifier), self.log_time, 'job-1', self.group.pk, payload['prompt_user_identifier'], json.dumps(payload)],
            )

    def remove_source_logs(self):
        """エクスポート元のログを消し、別の環境に取り込む状況を作る。"""
        with connection.cursor() as cur:
            cur.execute('DELETE FROM generation_logs')
            cur.execute('DELETE FROM message_histories')
        ChatAnalyticsDaily.objects.all().delete()

    def import_logs(self, data, **kwargs):
        result = self.run_import(data, **kwargs)
        with ExportReader(io.BytesIO(data)) as reader:
            LogImporter(reader, result, self.target_group).run()
        return result

    def generation_logs(self, group):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT prompt_identifier::text, lookup_key, group_id, prompt_user_identifier, payload FROM generation_logs '
                'WHERE group_id = %s ORDER BY generated_at', [group.pk],
            )
            return [
                row[:4] + (json.loads(row[4]) if isinstance(row[4], str) else row[4],)
                for row in cur.fetchall()
            ]

    def messages(self, prompt_identifier):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT composite_key, session_id, message FROM message_histories WHERE prompt_identifier = %s ORDER BY id',
                [str(prompt_identifier)],
            )
            return cur.fetchall()

    def test_fresh_environment(self):
        data = self.zip_bytes()
        prompt_id = str(self.prompt.identifier)
        self.remove_source_data()
        self.remove_source_logs()
        result = self.import_logs(data)

        member = User.objects.get(email='member@example.com')
        member_key = generate_user_hash(member)
        target_owner_key = generate_user_hash(self.target_owner)
        self.assertNotEqual(member_key, self.member_key)

        logs = self.generation_logs(self.target_group)
        self.assertEqual(len(logs), 3)
        by_key = {row[4]['user_key']: row for row in logs}
        # 移行元のユーザーのログは、取り込み先のユーザーのものになる
        self.assertEqual(set(by_key), {member_key, target_owner_key, 'widget-user'})
        owner_row = by_key[target_owner_key]
        self.assertEqual(owner_row[0], prompt_id)
        self.assertEqual(owner_row[1], 'job-1')
        self.assertEqual(owner_row[3], f'{prompt_id}_{target_owner_key}')
        self.assertEqual(owner_row[4]['prompt_user_identifier'], f'{prompt_id}_{target_owner_key}')
        self.assertEqual(owner_row[4]['group_id'], self.target_group.pk)
        self.assertEqual(owner_row[4]['use_model_id'], self.llm.pk)
        self.assertEqual(owner_row[4]['search_engine_id'], self.engine.pk)
        # チャットウィジェットから渡された値は、そのまま
        self.assertEqual(by_key['widget-user'][3], f'{prompt_id}_widget-user')

        messages = self.messages(prompt_id)
        self.assertEqual([(m[0], m[1]) for m in messages], [(f'{prompt_id}::s1', 's1')] * 2 + [(f'{prompt_id}::s2', 's2')])
        self.assertEqual(json.loads(messages[0][2])['data']['content'], 'こんにちは')

        analytics = ChatAnalyticsDaily.objects.get(group=self.target_group)
        self.assertEqual((analytics.user_key, analytics.msg_count, str(analytics.prompt_identifier)), (member_key, 3, prompt_id))
        self.assertEqual(result.counts['generation_logs'], 3)
        self.assertEqual(result.counts['message_histories'], 2)
        self.assertEqual(result.counts['chat_analytics_daily'], 1)

    def test_nul_characters_in_generation_logs_are_removed(self):
        data = self.zip_bytes()
        # DynamoDBから出力したログには、添付したPDFの中身などでNUL文字が含まれることがある
        source = io.BytesIO(data)
        target = io.BytesIO()
        with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, 'w') as dst:
            for info in src.infolist():
                body = src.read(info)
                if info.filename == fmt.GENERATION_LOGS_PATH:
                    lines = []
                    for line in body.decode().splitlines():
                        log = json.loads(line)
                        if log['user_key'] == self.owner_key:
                            log['context'][0]['page_content'] = 'stream\x00本文\x00'
                            log['extra\x00'] = ['a\x00b']
                        lines.append(json.dumps(log, ensure_ascii=False))
                    body = ('\n'.join(lines) + '\n').encode()
                dst.writestr(info, body)
        self.remove_source_data()
        self.remove_source_logs()
        result = self.import_logs(target.getvalue())

        self.assertEqual(result.counts['generation_logs'], 3)
        owner_log = next(row[4] for row in self.generation_logs(self.target_group) if row[1] == 'job-1')
        self.assertEqual(owner_log['context'][0]['page_content'], 'stream本文')
        self.assertEqual(owner_log['extra'], ['ab'])
        self.assertTrue(any('NUL文字' in action and '1 件' in action for action in result.actions))

    def test_same_environment_rewrites_identifiers(self):
        data = self.zip_bytes()
        result = self.import_logs(data)
        new_prompt = result.prompt_ids[str(self.prompt.identifier)]
        new_store = result.store_ids[str(self.store.identifier)]
        new_pdf = result.document_ids[str(self.pdf.identifier)]

        logs = self.generation_logs(self.target_group)
        self.assertEqual({row[0] for row in logs}, {new_prompt})
        owner_log = next(row[4] for row in logs if row[4].get('lookup_key') == 'job-1')
        self.assertEqual(owner_log['knowledge_store_identifier'], new_store)
        context = owner_log['context'][0]
        self.assertEqual(context['knowledge_store_identifier'], new_store)
        self.assertEqual(context['knowledge_document_identifier'], new_pdf)
        self.assertEqual(context['ref_doc_id'], f'{new_pdf}_1')
        self.assertEqual(context['file_name'], f'{self.pdf.identifier}.pdf')
        self.assertEqual(len(self.messages(new_prompt)), 3)
        self.assertEqual(str(ChatAnalyticsDaily.objects.get(group=self.target_group).prompt_identifier), new_prompt)
        # 既にいるメンバーは同じユーザーなので、キーも同じ
        member_log = next(row[4] for row in logs if row[4].get('user_key') == self.member_key)
        self.assertEqual(member_log['prompt_user_identifier'], f'{new_prompt}_{self.member_key}')
        # 移行元のログはそのまま
        self.assertEqual(len(self.generation_logs(self.group)), 2)
        self.assertEqual(len(self.messages(self.prompt.identifier)), 3)

    def test_members_not_exported_keep_their_keys(self):
        data = self.zip_bytes(include_members=False)
        self.remove_source_data()
        self.remove_source_logs()
        self.import_logs(data)
        keys = {row[4]['user_key'] for row in self.generation_logs(self.target_group)}
        self.assertIn(self.member_key, keys)
        self.assertIn(generate_user_hash(self.target_owner), keys)
        self.assertEqual(ChatAnalyticsDaily.objects.get(group=self.target_group).user_key, self.member_key)

    def test_models_and_engines_are_matched_by_name(self):
        data = self.zip_bytes()
        self.remove_source_data()
        self.remove_source_logs()
        # 取り込み先では連番IDが違う
        AIModel.objects.filter(pk=self.llm.pk).delete()
        llm = AIModel.objects.create(name='gpt-test', ai_model_type='LLM', ai_model_class='OPENAI', ai_model_name='gpt-test')
        SearchEngine.objects.filter(pk=self.engine.pk).delete()
        self.import_logs(data)
        log = next(row[4] for row in self.generation_logs(self.target_group) if row[4].get('lookup_key') == 'job-1')
        self.assertEqual(log['use_model_id'], llm.pk)
        self.assertIsNone(log['search_engine_id'])

    def test_existing_logs_are_kept(self):
        data = self.zip_bytes()
        self.remove_source_data()
        # ログだけが残っている（前に取り込んだ）環境
        result = self.import_logs(data)
        self.assertEqual(result.counts['generation_logs'], 0)
        self.assertTrue(any('生成ログが既にあった' in a for a in result.actions))
        self.assertEqual(result.counts['message_histories'], 0)
        self.assertEqual(len(self.messages(self.prompt.identifier)), 3)
        self.assertEqual(len(self.generation_logs(self.group)), 2)
