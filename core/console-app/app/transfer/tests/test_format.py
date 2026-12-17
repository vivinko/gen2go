"""エクスポートファイルの形式（format.py）のテスト。データベースを使わない。"""

import datetime
import decimal
import unittest
import uuid

from transfer import format as fmt
from transfer.format import FormatError


class ValueConversionTests(unittest.TestCase):
    def test_to_iso_converts_to_utc(self):
        jst = datetime.timezone(datetime.timedelta(hours=9))
        value = datetime.datetime(2026, 12, 16, 9, 0, tzinfo=jst)
        self.assertEqual(fmt.to_iso(value), '2026-12-16T00:00:00+00:00')

    def test_to_iso_treats_naive_as_utc(self):
        self.assertEqual(fmt.to_iso(datetime.datetime(2026, 1, 2, 3, 4, 5)), '2026-01-02T03:04:05+00:00')
        self.assertIsNone(fmt.to_iso(None))

    def test_parse_iso_round_trip_and_z_suffix(self):
        value = datetime.datetime(2026, 12, 16, 1, 2, 3, 456000, tzinfo=datetime.timezone.utc)
        self.assertEqual(fmt.parse_iso(fmt.to_iso(value)), value)
        self.assertEqual(fmt.parse_iso('2026-12-16T01:02:03.456Z'), value)
        self.assertIsNone(fmt.parse_iso(None))
        with self.assertRaises(FormatError):
            fmt.parse_iso('not a date')

    def test_dumps_converts_special_values(self):
        ident = uuid.UUID('12345678-1234-5678-1234-567812345678')
        text = fmt.dumps({
            'id': ident,
            'int': decimal.Decimal('3'),
            'float': decimal.Decimal('0.25'),
            'date': datetime.date(2026, 12, 16),
            'name': '日本語',
        })
        self.assertIn('"12345678-1234-5678-1234-567812345678"', text)
        self.assertIn('"int": 3,', text)
        self.assertIn('"float": 0.25', text)
        self.assertIn('"2026-12-16"', text)
        self.assertIn('日本語', text)

    def test_embedding_round_trip_is_float32(self):
        values = [0.1, -2.5, 3.0, 1e-7]
        decoded = fmt.decode_embedding(fmt.encode_embedding(values))
        self.assertEqual(len(decoded), 4)
        for original, restored in zip(values, decoded):
            self.assertAlmostEqual(original, restored, places=6)
        # 3072次元で12KB（base64で約16KB）
        self.assertEqual(len(fmt.encode_embedding([0.0] * 3072)), 16384)

    def test_decode_embedding_rejects_bad_input(self):
        with self.assertRaises(FormatError):
            fmt.decode_embedding('***')
        with self.assertRaises(FormatError):
            fmt.decode_embedding('AAA=')  # 2バイト


class NameTests(unittest.TestCase):
    def test_safe_name_replaces_unsafe_characters(self):
        self.assertEqual(fmt.safe_name('a/b\\c:d*e?f"g<h>i|j.pdf'), 'a_b_c_d_e_f_g_h_i_j.pdf')
        self.assertEqual(fmt.safe_name('../..'), '_')
        self.assertEqual(fmt.safe_name('  .hidden. '), 'hidden')
        self.assertEqual(fmt.safe_name(''), 'untitled')
        self.assertEqual(fmt.safe_name(None, 'store'), 'store')
        self.assertEqual(fmt.safe_name('CON.txt'), '_CON.txt')

    def test_safe_name_truncates_keeping_extension(self):
        name = fmt.safe_name('あ' * 200 + '.pdf')
        self.assertEqual(len(name), fmt.MAX_NAME_LENGTH)
        self.assertTrue(name.endswith('.pdf'))

    def test_safe_name_normalizes_to_nfc(self):
        # macOSから来た濁点の分かれた名前
        self.assertEqual(fmt.safe_name('か\u3099.txt'), 'が.txt')

    def test_name_allocator_numbers_duplicates_ignoring_case(self):
        names = fmt.NameAllocator()
        self.assertEqual(names.allocate('報告書.pdf'), '報告書.pdf')
        self.assertEqual(names.allocate('報告書.pdf'), '報告書 (2).pdf')
        self.assertEqual(names.allocate('報告書.PDF'), '報告書 (3).PDF')
        self.assertEqual(names.allocate('README'), 'README')
        self.assertEqual(names.allocate('readme'), 'readme (2)')

    def test_is_safe_member_path(self):
        for path in ('manifest.json', 'knowledge_stores/a/files/b.pdf', 'logs/'):
            self.assertTrue(fmt.is_safe_member_path(path), path)
        for path in ('', '/etc/passwd', '../x', 'a/../b', 'a//b', './a', 'a\\b', 'C:/x', 'c:x'):
            self.assertFalse(fmt.is_safe_member_path(path), path)


def _manifest(**overrides):
    manifest = {
        'format': fmt.FORMAT, 'version': fmt.VERSION, 'exported_at': '2026-12-16T00:00:00+00:00',
        'source': {'kind': 'oss', 'app_version': None}, 'options': {}, 'counts': {'users': 1}, 'warnings': [],
    }
    manifest.update(overrides)
    return manifest


def _user(ref='u1', is_owner=True, **overrides):
    user = {
        'ref': ref, 'is_owner': is_owner, 'username': ref, 'email': f'{ref}@example.com',
        'password': None, 'role': 'CREATOR', 'user_configs': {}, 'emails': [],
    }
    user.update(overrides)
    return user


class ValidationTests(unittest.TestCase):
    def test_manifest(self):
        fmt.validate_manifest(_manifest())
        for bad in (
            _manifest(format='other'),
            _manifest(version=fmt.VERSION + 1),
            _manifest(version=0),
            _manifest(version=True),
            _manifest(source={'kind': 'unknown'}),
            _manifest(counts={'users': -1}),
            _manifest(warnings=[1]),
            _manifest(exported_at='yesterday'),
        ):
            with self.assertRaises(FormatError):
                fmt.validate_manifest(bad)
        with self.assertRaises(FormatError):
            fmt.validate_manifest([])

    def test_users_require_exactly_one_owner_and_unique_refs(self):
        fmt.validate_users([_user('u1'), _user('u2', is_owner=False, role='CHAT_ONLY')])
        for bad in (
            [],
            [_user('u1', is_owner=False)],
            [_user('u1'), _user('u2')],
            [_user('u1'), _user('u1', is_owner=False)],
            [_user('u1', role='ADMIN')],
            [_user('u1', password=123)],
            [_user('u1', user_configs={'x': 1})],
        ):
            with self.assertRaises(FormatError):
                fmt.validate_users(bad)

    def test_prompts(self):
        prompt = {
            'identifier': str(uuid.uuid4()), 'name': 'p', 'knowledge_store': None,
            'use_model': {'ai_model_class': 'OPENAI', 'ai_model_name': 'gpt'},
            'tools': [{'name': 't', 'invoke_prompt': None, 'params': []}],
        }
        fmt.validate_prompts([prompt])
        for change in (
            {'identifier': 'x'},
            {'use_model': {'ai_model_class': 'OPENAI'}},
            {'knowledge_store': 'x'},
            {'tools': [{'name': 't', 'invoke_prompt': 'x'}]},
            {'examples': {}},
        ):
            with self.assertRaises(FormatError):
                fmt.validate_prompts([dict(prompt, **change)])
        with self.assertRaises(FormatError):
            fmt.validate_prompts([prompt, prompt])

    def test_store(self):
        store = {
            'identifier': str(uuid.uuid4()), 'name': 's', 'has_vectors': False,
            'embedding_model': {'ai_model_class': 'OPENAI', 'ai_model_name': 'e', 'dimensions': 3},
            'documents': [
                {'identifier': str(uuid.uuid4()), 'source_type': 'FILE', 'file': 'knowledge_stores/s/files/a.pdf'},
                {'identifier': str(uuid.uuid4()), 'source_type': 'URL', 'file': None},
            ],
        }
        fmt.validate_store(store, 'store.json')
        with self.assertRaises(FormatError):
            fmt.validate_store(dict(store, embedding_model={'ai_model_class': 'OPENAI', 'ai_model_name': 'e'}), 'x')
        with self.assertRaises(FormatError):
            fmt.validate_store(dict(store, documents=[{'identifier': str(uuid.uuid4()), 'source_type': 'URL', 'file': 'a'}]), 'x')
        with self.assertRaises(FormatError):
            fmt.validate_store(dict(store, documents=store['documents'][:1] * 2), 'x')
