"""インデクサジョブキューへのアクセスをこのモジュールに集約する。

インデックス作成ジョブは`indexer_jobs`テーブル（PostgresIndexJobQueue）に投入し、
core/indexerの常駐ワーカーが処理する。
"""

from core.generation_log_store import _EngineSession, _build_postgres_engine
from gen2go_platform.queue.base import IndexJobQueue
from gen2go_platform.queue.postgres import PostgresIndexJobQueue


def get_index_job_queue() -> IndexJobQueue:
    engine = _build_postgres_engine()
    return PostgresIndexJobQueue(db_session_factory=lambda: _EngineSession(engine))
