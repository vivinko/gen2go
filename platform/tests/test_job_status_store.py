"""gen2go_platform.kvstore.job_status_store.JobStatusStore のテスト。"""

from unittest.mock import MagicMock

import pytest

from gen2go_platform.kvstore.job_status_store import JobStatusStore, JobStatusRecord


def _postgres_store():
    """storeと、実際に使われるSession(MagicMock)を返す。

    db_session_factoryは「呼ぶたびにSessionを返すcallable」（PostgresIndexJobQueue
    と同じ契約）なので、Session自身ではなく `MagicMock(return_value=session)` を渡す。
    """
    session = MagicMock()
    session_factory = MagicMock(return_value=session)
    store = JobStatusStore(db_session_factory=session_factory)
    return store, session


def test_requires_db_session_factory():
    with pytest.raises(ValueError):
        JobStatusStore(db_session_factory=None)


def test_put_status_inserts_and_commits():
    store, session = _postgres_store()

    store.put_status(
        job_id='job-1',
        identifier='prompt-1',
        status='queued',
        stage_code='queued',
        stage_label='キュー待ち',
        stage_ordinal=0,
        stage_total=4,
        progress=None,
        status_message=None,
        result_lookup_key=None,
    )

    session.execute.assert_called_once()
    params = session.execute.call_args.args[1]
    assert params['job_id'] == 'job-1'
    assert params['item_key'] == 'status'
    assert '"status": "queued"' in params['item_json']
    session.commit.assert_called_once()
    session.close.assert_called_once()
    session.rollback.assert_not_called()


def test_put_status_rolls_back_on_error():
    store, session = _postgres_store()
    session.execute.side_effect = RuntimeError('db down')

    with pytest.raises(RuntimeError):
        store.put_status(
            job_id='job-1',
            identifier='prompt-1',
            status='failed',
            stage_code='failed',
            stage_label=None,
            stage_ordinal=None,
            stage_total=None,
            progress=None,
            status_message=None,
            result_lookup_key=None,
        )

    session.rollback.assert_called_once()
    session.close.assert_called_once()
    session.commit.assert_not_called()


def test_get_status_coerces_jsonb_dict():
    store, session = _postgres_store()
    row = MagicMock()
    row.__getitem__.return_value = {
        'identifier': 'prompt-1',
        'status': 'completed',
        'stage_code': 'completed',
        'progress': 100,
    }
    session.execute.return_value.fetchone.return_value = row

    record = store.get_status('job-1', identifier='prompt-1')

    assert record.status == 'completed'
    assert record.progress == 100
    session.close.assert_called_once()


def test_get_status_returns_none_when_missing():
    store, session = _postgres_store()
    session.execute.return_value.fetchone.return_value = None

    assert store.get_status('job-1') is None


def test_list_events_coerces_each_row():
    store, session = _postgres_store()
    row1 = MagicMock()
    row1.__getitem__.return_value = {'identifier': 'prompt-1', 'timestamp': 't1', 'message': 'first'}
    row2 = MagicMock()
    row2.__getitem__.return_value = {'identifier': 'prompt-1', 'timestamp': 't2', 'message': 'second'}
    session.execute.return_value.fetchall.return_value = [row1, row2]

    events = store.list_events('job-1')

    assert [e['message'] for e in events] == ['first', 'second']


def test_append_progress_log_skips_empty_content_and_forwards_rest():
    import json

    store, session = _postgres_store()

    store.append_progress_log(
        job_id='job-1',
        identifier='prompt-1',
        stage='queued',
        log_entries=[
            {'content': ''},
            {'content': 'progress update', 'extra': 'meta'},
        ],
    )

    # 空contentの1件はスキップされ、有効な1件だけINSERT（=put_event）される。
    assert session.execute.call_count == 1
    params = session.execute.call_args.args[1]
    assert params['item_key'].startswith('event#')
    item = json.loads(params['item_json'])
    assert item['message'] == 'progress update'
    assert item['payload'] == {'extra': 'meta'}
