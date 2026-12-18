"""gen2go_platform.kvstore.generation_log_store.GenerationLogStore のテスト。"""

import json
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from gen2go_platform.kvstore.generation_log_store import GenerationLogStore


def _postgres_store():
    session = MagicMock()
    session_factory = MagicMock(return_value=session)
    store = GenerationLogStore(db_session_factory=session_factory)
    return store, session


def test_requires_db_session_factory():
    with pytest.raises(ValueError):
        GenerationLogStore(db_session_factory=None)


# ----------------------------
# put_log
# ----------------------------

def test_put_log_keeps_large_fields_in_payload():
    store, session = _postgres_store()

    generation_log = {
        'prompt_identifier': 'p-1',
        'generated_at': '2026-08-10T00:00:00+00:00',
        'lookup_key': 'job-1',
        'group_id': 5,
        'human_message': 'x' * 500_000,
    }
    store.put_log(generation_log)

    # 大きなフィールドも削られずpayloadに残る。
    assert 'human_message' in generation_log
    session.execute.assert_called_once()
    params = session.execute.call_args.args[1]
    assert params['prompt_identifier'] == 'p-1'
    assert params['lookup_key'] == 'job-1'
    assert params['group_id'] == 5
    session.commit.assert_called_once()


def test_put_log_removes_nul_characters():
    store, session = _postgres_store()

    store.put_log({
        'prompt_identifier': 'p-1',
        'generated_at': '2026-08-10T00:00:00+00:00',
        'prompt_user_identifier': 'p-1_user\x00',
        'context': [{'page_content': 'stream\x00本文', 'meta\x00': ['a\x00b']}],
    })

    params = session.execute.call_args.args[1]
    assert '\x00' not in params['payload']
    assert '\\u0000' not in params['payload']
    assert json.loads(params['payload'])['context'] == [{'page_content': 'stream本文', 'meta': ['ab']}]
    assert params['prompt_user_identifier'] == 'p-1_user'


# ----------------------------
# get_item
# ----------------------------

def test_get_item_coerces_jsonb():
    store, session = _postgres_store()
    row = MagicMock()
    row.__getitem__.return_value = {
        'prompt_identifier': 'p-1',
        'generated_at': '2026-08-10T00:00:00+00:00',
    }
    session.execute.return_value.fetchone.return_value = row

    item = store.get_item('p-1', '2026-08-10T00:00:00+00:00')

    assert item['prompt_identifier'] == 'p-1'
    session.close.assert_called_once()


# ----------------------------
# query_by_prompt / query_by_group / query_by_user_session / query_by_lookup_key
# ----------------------------

def test_query_by_prompt_orders_and_limits():
    store, session = _postgres_store()
    row = MagicMock()
    row.__getitem__.return_value = {'prompt_identifier': 'p-1'}
    session.execute.return_value.fetchall.return_value = [row]

    items = store.query_by_prompt('p-1', 'start', 'end', scan_forward=True, limit=5)

    assert len(items) == 1
    sql = str(session.execute.call_args.args[0])
    assert 'ORDER BY generated_at ASC' in sql
    assert 'LIMIT :limit' in sql
    params = session.execute.call_args.args[1]
    assert params['limit'] == 5


def test_query_by_group_filters_by_group_id():
    store, session = _postgres_store()
    session.execute.return_value.fetchall.return_value = []

    store.query_by_group(42, 'start', 'end')

    params = session.execute.call_args.args[1]
    assert params['group_id'] == 42


def test_query_by_user_session_filters_by_prompt_user_identifier():
    store, session = _postgres_store()
    session.execute.return_value.fetchall.return_value = []

    store.query_by_user_session('p-1_user-1', 'start', 'end')

    params = session.execute.call_args.args[1]
    assert params['puid'] == 'p-1_user-1'


def test_query_by_lookup_key_returns_payload_or_none():
    store, session = _postgres_store()
    row = MagicMock()
    row.__getitem__.return_value = '{"prompt_identifier": "p-1", "lookup_key": "job-1"}'
    session.execute.return_value.fetchone.return_value = row

    item = store.query_by_lookup_key('p-1', 'job-1')

    assert item == {'prompt_identifier': 'p-1', 'lookup_key': 'job-1'}
    params = session.execute.call_args.args[1]
    assert params == {'pid': 'p-1', 'lookup_key': 'job-1'}

    session.execute.return_value.fetchone.return_value = None
    assert store.query_by_lookup_key('p-1', 'missing') is None


def test_put_log_serializes_decimal_values():
    import json

    store, session = _postgres_store()
    store.put_log({
        'prompt_identifier': 'p-1',
        'generated_at': '2026-08-10T00:00:00+00:00',
        'generation_time': Decimal('1.5'),
    })

    payload = json.loads(session.execute.call_args.args[1]['payload'])
    assert payload['generation_time'] == 1.5
