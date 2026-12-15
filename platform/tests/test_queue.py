"""gen2go_platform.queue のテスト。"""

from unittest.mock import MagicMock

import pytest

from gen2go_platform.queue.postgres import PostgresIndexJobQueue


def test_postgres_enqueue_inserts_and_commits():
    fake_session = MagicMock()
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresIndexJobQueue(db_session_factory=session_factory)

    payload = {'knowledge_store_identifier': 'ks-1', 'source_type': 'TEXT', 'job_id': 'job-1'}
    queue.enqueue(payload)

    fake_session.execute.assert_called_once()
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()
    fake_session.rollback.assert_not_called()


def test_postgres_enqueue_rolls_back_on_error():
    fake_session = MagicMock()
    fake_session.execute.side_effect = RuntimeError('db down')
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresIndexJobQueue(db_session_factory=session_factory)

    with pytest.raises(RuntimeError):
        queue.enqueue({'knowledge_store_identifier': 'ks-1', 'source_type': 'TEXT', 'job_id': 'job-1'})

    fake_session.rollback.assert_called_once()
    fake_session.close.assert_called_once()
    fake_session.commit.assert_not_called()


def _row(id=1, ks='ks-1', source_type='TEXT', job_id='job-1'):
    return {
        'id': id,
        'knowledge_store_identifier': ks,
        'source_type': source_type,
        'job_id': job_id,
    }


def test_postgres_poll_returns_none_when_no_row():
    fake_session = MagicMock()
    fake_session.execute.return_value.mappings.return_value.first.return_value = None
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresIndexJobQueue(db_session_factory=session_factory)

    job = queue.poll()

    assert job is None
    # SELECTのみでUPDATEは呼ばれない
    assert fake_session.execute.call_count == 1
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()


def test_postgres_poll_claims_row_and_returns_job():
    fake_session = MagicMock()
    fake_session.execute.return_value.mappings.return_value.first.return_value = _row()
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresIndexJobQueue(db_session_factory=session_factory)

    job = queue.poll()

    assert job is not None
    assert job.payload == {'knowledge_store_identifier': 'ks-1', 'source_type': 'TEXT', 'job_id': 'job-1'}
    assert job.handle == 1
    # SELECT ... FOR UPDATE SKIP LOCKED の後、processingへのUPDATEも呼ばれる
    assert fake_session.execute.call_count == 2
    update_args = fake_session.execute.call_args_list[1]
    assert update_args[0][1] == {'id': 1}
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()


def test_postgres_poll_rolls_back_on_error():
    fake_session = MagicMock()
    fake_session.execute.side_effect = RuntimeError('db down')
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresIndexJobQueue(db_session_factory=session_factory)

    with pytest.raises(RuntimeError):
        queue.poll()

    fake_session.rollback.assert_called_once()
    fake_session.close.assert_called_once()


def test_postgres_ack_marks_done():
    fake_session = MagicMock()
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresIndexJobQueue(db_session_factory=session_factory)

    from gen2go_platform.queue.base import Job
    queue.ack(Job(payload={}, handle=42))

    fake_session.execute.assert_called_once()
    assert fake_session.execute.call_args[0][1] == {'id': 42}
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()


def test_postgres_nack_returns_to_pending():
    fake_session = MagicMock()
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresIndexJobQueue(db_session_factory=session_factory)

    from gen2go_platform.queue.base import Job
    queue.nack(Job(payload={}, handle=42))

    fake_session.execute.assert_called_once()
    assert fake_session.execute.call_args[0][1] == {'id': 42}
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()
