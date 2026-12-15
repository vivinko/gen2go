"""PostgreSQLベースの IndexJobQueue 実装。

`indexer_jobs` テーブル（core/console-app/app/console/migrations/
0074_indexer_jobs_queue_table.py で作成）+
`SELECT ... FOR UPDATE SKIP LOCKED` パターン。
Redis/RabbitMQ/ElasticMQ等の別メッセージブローカーを持ち込まず、
PostgreSQLのみでDocker Compose環境を完結させるための実装。

送信側（enqueue）と受信側のポーリングワーカー用（poll/ack/nack）の両方を持つ。

payloadは {'knowledge_store_identifier': ..., 'source_type': ...,
'job_id': ...} の形式を想定する。

poll()は `SELECT ... FOR UPDATE SKIP LOCKED` で1件だけ確保し、
`status='processing'` に更新して返す。該当行がなければ即座に `None` を
返す（サーバ側での待機は行わない。ポーリング間隔の制御は呼び出し側の
ワーカーループが `time.sleep()` で行う設計。`wait_seconds` 引数は
インターフェースに残しているが、Postgres実装では未使用）。

リトライ方針はシンプルさを優先し、`nack()` は無条件に `status='pending'`
へ戻す（最大リトライ回数によるDLQ相当の仕組みは設けない。無限リトライで
処理し続けても、失敗の実体は `KnowledgeDocument.status='ERROR'` として
ユーザーに見える形になるため、それで十分と判断）。`attempts` 列は
可観測性のためだけにインクリメントする。
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from gen2go_platform.queue.base import IndexJobQueue, Job

_INSERT_SQL = """
INSERT INTO indexer_jobs (knowledge_store_identifier, source_type, job_id, status)
VALUES (:knowledge_store_identifier, :source_type, :job_id, 'pending')
"""

_POLL_SELECT_SQL = """
SELECT id, knowledge_store_identifier, source_type, job_id
FROM indexer_jobs
WHERE status = 'pending'
ORDER BY created_at ASC
FOR UPDATE SKIP LOCKED
LIMIT 1
"""

_POLL_CLAIM_SQL = """
UPDATE indexer_jobs
SET status = 'processing', attempts = attempts + 1, locked_at = now()
WHERE id = :id
"""

_ACK_SQL = """
UPDATE indexer_jobs SET status = 'done' WHERE id = :id
"""

_NACK_SQL = """
UPDATE indexer_jobs SET status = 'pending', locked_at = NULL WHERE id = :id
"""


class PostgresIndexJobQueue(IndexJobQueue):
    def __init__(self, db_session_factory: Callable[[], Any]):
        """
        Args:
            db_session_factory: 呼ぶたびに新しいSQLAlchemy Sessionを返す
                callable（例: `sessionmaker(bind=engine)`が返すクラス自体）。
        """
        self._db_session_factory = db_session_factory

    def enqueue(self, payload: dict[str, Any]) -> None:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            db.execute(
                text(_INSERT_SQL),
                {
                    'knowledge_store_identifier': str(payload['knowledge_store_identifier']),
                    'source_type': payload['source_type'],
                    'job_id': str(payload['job_id']),
                },
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def poll(self, wait_seconds: int = 20) -> Optional[Job]:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            row = db.execute(text(_POLL_SELECT_SQL)).mappings().first()
            if row is None:
                db.commit()  # トランザクションを開かないSELECTだが、接続をきれいに返す
                return None
            db.execute(text(_POLL_CLAIM_SQL), {'id': row['id']})
            db.commit()
            payload = {
                'knowledge_store_identifier': str(row['knowledge_store_identifier']),
                'source_type': row['source_type'],
                'job_id': str(row['job_id']),
            }
            return Job(payload=payload, handle=row['id'])
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def ack(self, job: Job) -> None:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            db.execute(text(_ACK_SQL), {'id': job.handle})
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def nack(self, job: Job) -> None:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            db.execute(text(_NACK_SQL), {'id': job.handle})
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
