from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parents[1] / 'app'
if str(APP_DIR) not in sys.path:
    sys.path.append(str(APP_DIR))

from util.answer_payload import merge_payload, split_trailing_payload

OPTIONS = ['出張の申請期限はいつですか？', '宿泊費の上限はいくらですか？']


def test_splits_json_after_answer():
    text = '日帰り出張は1,000円です。 {"type":"suggest","options":["出張の申請期限はいつですか？","宿泊費の上限はいくらですか？"]}'
    answer, payload = split_trailing_payload(text)
    assert answer == '日帰り出張は1,000円です。'
    assert payload == {'type': 'suggest', 'options': OPTIONS}


def test_splits_fenced_json_after_answer():
    text = '回答です。\n\n```json\n{"type": "suggest", "options": ["a", "b"]}\n```\n'
    answer, payload = split_trailing_payload(text)
    assert answer == '回答です。'
    assert payload == {'type': 'suggest', 'options': ['a', 'b']}


def test_keeps_answer_without_json():
    text = '関数は `f() {}` のように書きます。'
    assert split_trailing_payload(text) == (text, None)


def test_keeps_unrelated_trailing_json():
    text = '設定例です。\n{"name": "x", "value": 1}'
    assert split_trailing_payload(text) == (text, None)


def test_keeps_json_in_the_middle():
    text = '{"type":"suggest","options":["a"]} のあとにも本文が続きます。'
    assert split_trailing_payload(text) == (text, None)


def test_partial_hides_unfinished_json_while_streaming():
    for tail in [' {', ' {"ty', ' {"type":"sugg', ' {"type":"suggest","options":["a"']:
        answer, payload = split_trailing_payload('回答です。' + tail, partial=True)
        assert answer == '回答です。'
        assert payload is None


def test_partial_keeps_other_braces():
    text = '例: {"name": "x"'
    assert split_trailing_payload(text, partial=True) == (text, None)
    assert split_trailing_payload('回答です。 {', partial=False) == ('回答です。 {', None)


def test_non_string_is_returned_as_is():
    assert split_trailing_payload(None) == (None, None)


def test_merge_prefers_payload_with_options():
    payload = {'type': 'suggest', 'options': ['x']}
    assert merge_payload(payload, {'type': 'suggest', 'options': ['y']}) == payload


def test_merge_fills_missing_options():
    assert merge_payload({'type': 'suggest', 'options': None}, {'options': ['y']}) == {'options': ['y'], 'type': 'suggest'}
    assert merge_payload(None, {'type': 'suggest', 'options': ['y']}) == {'type': 'suggest', 'options': ['y']}
    assert merge_payload(None, None) is None
