"""パッケージ全体が正しくインストール・importできることだけを確認するスモークテスト。

各モジュールの機能テストは、モジュールごとのテストファイルにある。
"""

import gen2go_platform
from gen2go_platform import object_storage
from gen2go_platform.queue import IndexJobQueue
from gen2go_platform.queue.base import Job
from gen2go_platform.queue.postgres import PostgresIndexJobQueue
from gen2go_platform.kvstore import job_status_store, generation_log_store, chat_message_history


def test_package_version():
    assert gen2go_platform.__version__ == "0.1.0"


def test_object_storage_smoke():
    # object_storage.get_s3_client/get_s3_resource は実装済み
    # （詳細テストは test_object_storage.py）。ここではimportのみ確認。
    assert callable(object_storage.get_s3_client)
    assert callable(object_storage.get_s3_resource)


def test_queue_classes_are_importable_and_abstract():
    assert issubclass(PostgresIndexJobQueue, IndexJobQueue)
    # Job は単純なデータ入れ物として import できることのみ確認
    job = Job(payload={"foo": "bar"}, handle="dummy-handle")
    assert job.payload == {"foo": "bar"}


def test_chat_message_history_smoke():
    # 詳細テストは test_chat_message_history.py。ここではimportと引数検証のみ確認する。
    import pytest

    assert callable(chat_message_history.get_chat_message_history)
    with pytest.raises(ValueError):
        chat_message_history.get_chat_message_history("prompt-1", "session-1", db_engine=None)


def test_job_status_store_smoke():
    # 詳細テストは test_job_status_store.py。ここではimportと引数検証のみ確認する。
    import pytest

    assert callable(job_status_store.JobStatusStore)
    with pytest.raises(ValueError):
        job_status_store.JobStatusStore(db_session_factory=None)


def test_generation_log_store_smoke():
    # 詳細テストは test_generation_log_store.py。ここではimportと引数検証のみ確認する。
    import pytest

    assert callable(generation_log_store.GenerationLogStore)
    with pytest.raises(ValueError):
        generation_log_store.GenerationLogStore(db_session_factory=None)
