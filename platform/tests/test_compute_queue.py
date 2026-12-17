"""gen2go_platform.queue.compute のテスト。"""

from unittest.mock import MagicMock

import pytest

from gen2go_platform.queue.base import Job
from gen2go_platform.queue.compute import PostgresComputeJobQueue


def _row(id=1, job_id='job-1', identifier='ident-1', job_kind='generate', s3_bucket='bucket', s3_key='key'):
    return {
        'id': id,
        'job_id': job_id,
        'identifier': identifier,
        'job_kind': job_kind,
        's3_bucket': s3_bucket,
        's3_key': s3_key,
    }


def test_enqueue_inserts_and_commits():
    fake_session = MagicMock()
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory)

    payload = {'job_id': 'job-1', 'identifier': 'ident-1', 'job_kind': 'generate', 's3_bucket': 'bucket', 's3_key': 'key'}
    queue.enqueue(payload)

    fake_session.execute.assert_called_once()
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()
    fake_session.rollback.assert_not_called()


def test_enqueue_defaults_job_kind_to_generate():
    fake_session = MagicMock()
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory)

    queue.enqueue({'job_id': 'job-1', 'identifier': 'ident-1', 's3_bucket': 'bucket', 's3_key': 'key'})

    params = fake_session.execute.call_args[0][1]
    assert params['job_kind'] == 'generate'


def test_enqueue_rolls_back_on_error():
    fake_session = MagicMock()
    fake_session.execute.side_effect = RuntimeError('db down')
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory)

    with pytest.raises(RuntimeError):
        queue.enqueue({'job_id': 'job-1', 'identifier': 'ident-1', 's3_bucket': 'bucket', 's3_key': 'key'})

    fake_session.rollback.assert_called_once()
    fake_session.close.assert_called_once()
    fake_session.commit.assert_not_called()


def test_poll_returns_none_when_no_row():
    fake_session = MagicMock()
    fake_session.execute.return_value.mappings.return_value.first.return_value = None
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory)

    job = queue.poll()

    assert job is None
    assert fake_session.execute.call_count == 1
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()


def test_poll_claims_row_and_returns_job():
    fake_session = MagicMock()
    fake_session.execute.return_value.mappings.return_value.first.return_value = _row()
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory)

    job = queue.poll()

    assert job is not None
    assert job.payload == {
        'job_id': 'job-1', 'identifier': 'ident-1', 'job_kind': 'generate',
        's3_bucket': 'bucket', 's3_key': 'key',
    }
    assert job.handle == 1
    assert fake_session.execute.call_count == 2
    update_args = fake_session.execute.call_args_list[1]
    assert update_args[0][1] == {'id': 1}
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()


def test_poll_rolls_back_on_error():
    fake_session = MagicMock()
    fake_session.execute.side_effect = RuntimeError('db down')
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory)

    with pytest.raises(RuntimeError):
        queue.poll()

    fake_session.rollback.assert_called_once()
    fake_session.close.assert_called_once()


def test_ack_marks_done():
    fake_session = MagicMock()
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory)

    queue.ack(Job(payload={}, handle=42))

    fake_session.execute.assert_called_once()
    assert fake_session.execute.call_args[0][1] == {'id': 42}
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()


def test_init_rejects_non_positive_max_attempts():
    with pytest.raises(ValueError):
        PostgresComputeJobQueue(db_session_factory=MagicMock(), max_attempts=0)


def test_nack_returns_to_pending_below_max_attempts():
    fake_session = MagicMock()
    fake_session.execute.return_value.scalar.return_value = 'pending'
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory, max_attempts=5)

    gave_up = queue.nack(Job(payload={}, handle=42))

    assert gave_up is False
    fake_session.execute.assert_called_once()
    assert fake_session.execute.call_args[0][1] == {'id': 42, 'max_attempts': 5}
    fake_session.commit.assert_called_once()
    fake_session.close.assert_called_once()


def test_nack_defaults_max_attempts_to_3():
    fake_session = MagicMock()
    fake_session.execute.return_value.scalar.return_value = 'pending'
    queue = PostgresComputeJobQueue(db_session_factory=MagicMock(return_value=fake_session))

    queue.nack(Job(payload={}, handle=42))

    assert fake_session.execute.call_args[0][1]['max_attempts'] == 3


def test_nack_reports_giving_up_when_job_marked_failed():
    fake_session = MagicMock()
    fake_session.execute.return_value.scalar.return_value = 'failed'
    session_factory = MagicMock(return_value=fake_session)
    queue = PostgresComputeJobQueue(db_session_factory=session_factory)

    assert queue.nack(Job(payload={}, handle=42)) is True
    fake_session.commit.assert_called_once()


def test_nack_rolls_back_on_error():
    fake_session = MagicMock()
    fake_session.execute.side_effect = RuntimeError('db down')
    queue = PostgresComputeJobQueue(db_session_factory=MagicMock(return_value=fake_session))

    with pytest.raises(RuntimeError):
        queue.nack(Job(payload={}, handle=42))

    fake_session.rollback.assert_called_once()
    fake_session.close.assert_called_once()
