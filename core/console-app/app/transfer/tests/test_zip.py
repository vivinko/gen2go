"""エクスポートファイルの書き出し（writer.py）と読み込み（reader.py）のテスト。データベースを使わない。"""

import io
import json
import uuid
import zipfile
import unittest

from transfer import format as fmt
from transfer.format import FormatError
from transfer.reader import ExportReader
from transfer.writer import ExportWriter

OWNER = {
    'ref': 'u1', 'is_owner': True, 'username': 'owner', 'email': 'owner@example.com',
    'emails': [{'email': 'owner@example.com', 'verified': True, 'primary': True}],
    'password': None, 'role': 'CREATOR', 'user_configs': {}, 'source_user_key': 'abc',
}
GROUP = {'name': 'テストグループ', 'configs': {'save_generation_log': '1'}}


def _prompt():
    return {'identifier': str(uuid.uuid4()), 'name': 'プロンプト', 'tools': [], 'examples': [], 'output_params': []}


def _store(name='社内規程'):
    return {
        'identifier': str(uuid.uuid4()), 'name': name,
        'embedding_model': {'ai_model_class': 'OPENAI', 'ai_model_name': 'text-embedding-3-large', 'dimensions': 3},
    }


def _document(source_type, **fields):
    document = {'identifier': str(uuid.uuid4()), 'source_type': source_type, 'source': '', 'text_source': ''}
    document.update(fields)
    return document


def _write_full(buffer, **writer_kwargs):
    """一通りの内容を書き、書いた値を返す。"""
    prompt = _prompt()
    store = _store()
    pdf = _document('FILE', source='x.pdf', text_source='就業規則.pdf')
    pdf2 = _document('FILE', source='y.pdf', text_source='就業規則.pdf')
    missing = _document('CSV', source='z.csv', text_source='消えた.csv')
    url = _document('URL', source='https://example.com/a')
    text = _document('TEXT', text_source='テキストで登録した内容')
    with ExportWriter(buffer, source_kind='oss', options={'include_vectors': True}, **writer_kwargs) as writer:
        writer.write_group(GROUP)
        writer.write_users([OWNER])
        writer.write_prompts([prompt])
        with writer.store(store) as store_writer:
            store_writer.add_document(pdf, fileobj=io.BytesIO(b'%PDF-1'))
            store_writer.add_document(pdf2, fileobj=io.BytesIO(b'%PDF-2'))
            store_writer.add_document(missing)
            store_writer.add_document(url)
            store_writer.add_document(text)
            with store_writer.vectors() as vectors:
                vectors.write('n1', '本文1', {'knowledge_document_identifier': pdf['identifier']}, [0.5, 0.25, -1.0])
                vectors.write('n2', '本文2', {}, [1.0, 2.0, 3.0])
        with writer.store(_store('社内規程')) as store_writer:
            pass
        with writer.jsonl(fmt.GENERATION_LOGS_PATH) as logs:
            logs.write({'prompt_identifier': prompt['identifier'], 'generated_at': '2026-12-16T00:00:00+00:00'})
            logs.write({'prompt_identifier': prompt['identifier'], 'generated_at': '2026-12-16T00:00:01+00:00'})
        with writer.jsonl(fmt.MESSAGE_HISTORIES_PATH) as histories:
            histories.write({'prompt_identifier': prompt['identifier'], 'session_id': 's', 'messages': []})
    return {'prompt': prompt, 'store': store, 'pdf': pdf, 'pdf2': pdf2, 'missing': missing, 'url': url, 'text': text}


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.buffer = io.BytesIO()
        self.values = _write_full(self.buffer)
        self.buffer.seek(0)

    def test_manifest_counts_and_warnings(self):
        with ExportReader(self.buffer) as reader:
            manifest = reader.manifest
        self.assertEqual(manifest['format'], fmt.FORMAT)
        self.assertEqual(manifest['version'], fmt.VERSION)
        self.assertEqual(manifest['source']['kind'], 'oss')
        self.assertEqual(manifest['options'], {'include_vectors': True})
        self.assertEqual(manifest['counts'], {
            'users': 1, 'prompts': 1, 'knowledge_stores': 2, 'knowledge_documents': 5, 'files': 2, 'vectors': 2,
            'generation_logs': 2, 'message_histories': 1, 'chat_analytics_daily': 0,
        })
        self.assertEqual(len(manifest['warnings']), 1)
        self.assertIn(self.values['missing']['identifier'], manifest['warnings'][0])

    def test_group_users_prompts(self):
        with ExportReader(self.buffer) as reader:
            self.assertEqual(reader.group, GROUP)
            self.assertEqual(reader.users, [OWNER])
            self.assertEqual(reader.prompts, [self.values['prompt']])

    def test_store_files_are_named_after_original_names(self):
        with ExportReader(self.buffer) as reader:
            self.assertEqual([s.folder for s in reader.stores], ['社内規程', '社内規程 (2)'])
            store = reader.stores[0]
            self.assertEqual(store.identifier, self.values['store']['identifier'])
            self.assertTrue(store.data['has_vectors'])
            self.assertFalse(reader.stores[1].data['has_vectors'])
            documents = {d['identifier']: d for d in store.documents}

            pdf = documents[self.values['pdf']['identifier']]
            self.assertEqual(pdf['file'], 'knowledge_stores/社内規程/files/就業規則.pdf')
            with store.open_file(pdf) as f:
                self.assertEqual(f.read(), b'%PDF-1')
            pdf2 = documents[self.values['pdf2']['identifier']]
            self.assertEqual(pdf2['file'], 'knowledge_stores/社内規程/files/就業規則 (2).pdf')

            self.assertIsNone(documents[self.values['missing']['identifier']]['file'])
            self.assertIsNone(store.open_file(documents[self.values['missing']['identifier']]))
            self.assertIsNone(documents[self.values['url']['identifier']]['file'])

            text = documents[self.values['text']['identifier']]
            self.assertEqual(text['file'], 'knowledge_stores/社内規程/texts/1.txt')
            with store.open_file(text) as f:
                self.assertEqual(f.read().decode('utf-8'), 'テキストで登録した内容')

    def test_urls_txt_lists_url_documents(self):
        with zipfile.ZipFile(self.buffer) as zf:
            self.assertEqual(zf.read('knowledge_stores/社内規程/urls.txt').decode('utf-8'), 'URL\thttps://example.com/a\n')

    def test_vectors(self):
        with ExportReader(self.buffer) as reader:
            vectors = list(reader.stores[0].iter_vectors())
            self.assertEqual(list(reader.stores[1].iter_vectors()), [])
        self.assertEqual([v['node_id'] for v in vectors], ['n1', 'n2'])
        self.assertEqual(vectors[0]['embedding'], [0.5, 0.25, -1.0])
        self.assertNotIn('embedding_b64', vectors[0])
        self.assertEqual(vectors[0]['metadata'], {'knowledge_document_identifier': self.values['pdf']['identifier']})

    def test_logs(self):
        with ExportReader(self.buffer) as reader:
            self.assertEqual(len(list(reader.iter_generation_logs())), 2)
            self.assertEqual(len(list(reader.iter_message_histories())), 1)
            self.assertEqual(list(reader.iter_chat_analytics_daily()), [])

    def test_file_names_use_utf8_flag(self):
        with zipfile.ZipFile(self.buffer) as zf:
            info = zf.getinfo('knowledge_stores/社内規程/files/就業規則.pdf')
            self.assertTrue(info.flag_bits & 0x800)
            self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
            self.assertEqual(zf.getinfo(fmt.MANIFEST_PATH).compress_type, zipfile.ZIP_DEFLATED)


class WriterFailureTests(unittest.TestCase):
    def test_exception_leaves_no_manifest(self):
        buffer = io.BytesIO()
        with self.assertRaises(RuntimeError):
            with ExportWriter(buffer, source_kind='oss', options={}) as writer:
                writer.write_group(GROUP)
                raise RuntimeError('boom')
        buffer.seek(0)
        with zipfile.ZipFile(buffer) as zf:
            self.assertNotIn(fmt.MANIFEST_PATH, zf.namelist())
        buffer.seek(0)
        with self.assertRaises(FormatError):
            ExportReader(buffer)

    def test_close_requires_core_files(self):
        with self.assertRaises(ValueError):
            with ExportWriter(io.BytesIO(), source_kind='oss', options={}) as writer:
                writer.write_group(GROUP)

    def test_rejects_invalid_users(self):
        with ExportWriter(io.BytesIO(), source_kind='saas', options={}) as writer:
            with self.assertRaises(FormatError):
                writer.write_users([dict(OWNER, is_owner=False)])
            writer.write_group(GROUP)
            writer.write_users([OWNER])
            writer.write_prompts([])

    def test_rejects_unknown_source_kind_and_log_path(self):
        with self.assertRaises(ValueError):
            ExportWriter(io.BytesIO(), source_kind='aws', options={})
        writer = ExportWriter(io.BytesIO(), source_kind='oss', options={})
        with self.assertRaises(ValueError):
            with writer.jsonl('logs/other.jsonl'):
                pass


def _zip_with(entries):
    """任意の内容のZIPを作る（読み込み側の検証のテスト用）。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as zf:
        for name, value in entries.items():
            data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode('utf-8')
            zf.writestr(name, data)
    buffer.seek(0)
    return buffer


def _valid_entries():
    return {
        fmt.MANIFEST_PATH: {
            'format': fmt.FORMAT, 'version': fmt.VERSION, 'exported_at': '2026-12-16T00:00:00+00:00',
            'source': {'kind': 'saas'}, 'options': {}, 'counts': {}, 'warnings': [],
        },
        fmt.GROUP_PATH: GROUP,
        fmt.USERS_PATH: [OWNER],
        fmt.PROMPTS_PATH: [],
    }


class ReaderValidationTests(unittest.TestCase):
    def test_minimal_zip_is_accepted(self):
        with ExportReader(_zip_with(_valid_entries())) as reader:
            self.assertEqual(reader.stores, [])
            self.assertEqual(list(reader.iter_generation_logs()), [])

    def test_not_a_zip(self):
        with self.assertRaises(FormatError):
            ExportReader(io.BytesIO(b'not a zip'))

    def test_missing_core_file(self):
        for name in (fmt.MANIFEST_PATH, fmt.GROUP_PATH, fmt.USERS_PATH, fmt.PROMPTS_PATH):
            entries = _valid_entries()
            del entries[name]
            with self.assertRaises(FormatError, msg=name):
                ExportReader(_zip_with(entries))

    def test_newer_version_is_rejected(self):
        entries = _valid_entries()
        entries[fmt.MANIFEST_PATH]['version'] = fmt.VERSION + 1
        with self.assertRaisesRegex(FormatError, '対応していない版'):
            ExportReader(_zip_with(entries))

    def test_unknown_fields_are_ignored(self):
        entries = _valid_entries()
        entries[fmt.MANIFEST_PATH]['future_field'] = 1
        entries[fmt.GROUP_PATH] = dict(GROUP, future_field=1)
        ExportReader(_zip_with(entries)).close()

    def test_path_traversal_is_rejected(self):
        for name in ('../evil.txt', '/abs.txt', 'a/../../b'):
            entries = _valid_entries()
            entries[name] = b'x'
            with self.assertRaises(FormatError, msg=name):
                ExportReader(_zip_with(entries))

    def test_size_and_entry_limits(self):
        entries = _valid_entries()
        entries['big.bin'] = b'0' * 10000
        with self.assertRaisesRegex(FormatError, '展開後のサイズ'):
            ExportReader(_zip_with(entries), max_uncompressed_size=5000)
        with self.assertRaisesRegex(FormatError, '項目が多すぎます'):
            ExportReader(_zip_with(entries), max_entries=3)

    def test_broken_json(self):
        entries = _valid_entries()
        entries[fmt.USERS_PATH] = b'{broken'
        with self.assertRaisesRegex(FormatError, 'JSONとして読めません'):
            ExportReader(_zip_with(entries))

    def test_store_file_must_be_inside_its_folder(self):
        store = dict(_store(), has_vectors=False, documents=[
            _document('FILE', file='knowledge_stores/other/files/a.pdf'),
        ])
        entries = _valid_entries()
        entries['knowledge_stores/a/store.json'] = store
        entries['knowledge_stores/other/files/a.pdf'] = b'x'
        with self.assertRaisesRegex(FormatError, 'ファイルがありません'):
            ExportReader(_zip_with(entries))

    def test_store_with_vectors_needs_vectors_file(self):
        entries = _valid_entries()
        entries['knowledge_stores/a/store.json'] = dict(_store(), has_vectors=True, documents=[])
        with self.assertRaisesRegex(FormatError, 'vectors.jsonl'):
            ExportReader(_zip_with(entries))

    def test_duplicate_store_identifier(self):
        store = dict(_store(), has_vectors=False, documents=[])
        entries = _valid_entries()
        entries['knowledge_stores/a/store.json'] = store
        entries['knowledge_stores/b/store.json'] = store
        with self.assertRaisesRegex(FormatError, '重複'):
            ExportReader(_zip_with(entries))

    def test_bad_jsonl_line_reports_line_number(self):
        entries = _valid_entries()
        entries[fmt.GENERATION_LOGS_PATH] = b'{"a": 1}\n\n[1]\n'
        with ExportReader(_zip_with(entries)) as reader:
            with self.assertRaisesRegex(FormatError, '3 行目'):
                list(reader.iter_generation_logs())

    def test_bad_vector_reports_line_number(self):
        entries = _valid_entries()
        entries['knowledge_stores/a/store.json'] = dict(_store(), has_vectors=True, documents=[])
        entries['knowledge_stores/a/vectors.jsonl'] = (
            json.dumps({'node_id': 'n', 'text': '', 'metadata': {}, 'embedding_b64': fmt.encode_embedding([1.0])}) + '\n'
            + json.dumps({'node_id': 'n', 'text': '', 'metadata': {}, 'embedding_b64': 'AAA='}) + '\n'
        ).encode('utf-8')
        with ExportReader(_zip_with(entries)) as reader:
            with self.assertRaisesRegex(FormatError, '2 行目'):
                list(reader.stores[0].iter_vectors())
