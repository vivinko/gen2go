"""PostgreSQLベースの ComputeJobQueue 実装（非同期の生成ジョブ）。

core/api/app/routers/jobs.py: _enqueue_job_core()がこのキューにジョブを入れ、
常駐ワーカー（core/api/app/worker_daemon.py）がポーリングして処理する。
`indexer_jobs`/`PostgresIndexJobQueue`と同じ
`SELECT ... FOR UPDATE SKIP LOCKED`パターンだが、テーブルもペイロードの形も
別物（indexer_jobsはナレッジドキュメントのインデックス投入用、compute_jobsは
S3に置いた生成ジョブのペイロードへのポインタ）のため、独立した実装として
`IndexJobQueue`とは別クラスにしている。

payloadは {'job_id': ..., 'identifier': ..., 'job_kind': ...,
's3_bucket': ..., 's3_key': ...} の形式を想定する。

リトライ方針: `nack()` は、試行回数（`attempts`、poll()で取り出すたびに1増える）が
`max_attempts` に達していなければ `status='pending'` に戻して再試行させ、達していれば
`status='failed'` にして以後取り出さない。生成ジョブの失敗はLLMのAPIキー未設定など
再試行しても直らないものが多く、無限に再試行するとLLM呼び出しの費用もかかり続けるため。
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from gen2go_platform.queue.base import Job

_INSERT_SQL = """
INSERT INTO compute_jobs (job_id, identifier, job_kind, s3_bucket, s3_key, status)
VALUES (:job_id, :identifier, :job_kind, :s3_bucket, :s3_key, 'pending')
"""

_POLL_SELECT_SQL = """
SELECT id, job_id, identifier, job_kind, s3_bucket, s3_key
FROM compute_jobs
WHERE status = 'pending'
ORDER BY created_at ASC
FOR UPDATE SKIP LOCKED
LIMIT 1
"""

_POLL_CLAIM_SQL = """
UPDATE compute_jobs
SET status = 'processing', attempts = attempts + 1, locked_at = now()
WHERE id = :id
"""

_ACK_SQL = """
UPDATE compute_jobs SET status = 'done' WHERE id = :id
"""

_NACK_SQL = """
UPDATE compute_jobs
SET status = CASE WHEN attempts >= :max_attempts THEN 'failed' ELSE 'pending' END,
    locked_at = NULL
WHERE id = :id
RETURNING status
"""

DEFAULT_MAX_ATTEMPTS = 3


class PostgresComputeJobQueue:
    def __init__(self, db_session_factory: Callable[[], Any], max_attempts: int = DEFAULT_MAX_ATTEMPTS):
        """
        Args:
            db_session_factory: 呼ぶたびに新しいSQLAlchemy Sessionを返す
                callable（例: `sessionmaker(bind=engine)`が返すクラス自体）。
            max_attempts: 1件のジョブを実行する最大回数（初回を含む）。1以上。
        """
        if max_attempts < 1:
            raise ValueError('max_attempts は1以上を指定してください。')
        self._db_session_factory = db_session_factory
        self._max_attempts = max_attempts

    def enqueue(self, payload: dict[str, Any]) -> None:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            db.execute(
                text(_INSERT_SQL),
                {
                    'job_id': str(payload['job_id']),
                    'identifier': str(payload['identifier']),
                    'job_kind': payload.get('job_kind') or 'generate',
                    's3_bucket': payload['s3_bucket'],
                    's3_key': payload['s3_key'],
                },
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def poll(self, wait_seconds: int = 20) -> Optional[Job]:
        # PostgresIndexJobQueue.poll()と同じ設計判断: 該当行がなければ即座に
        # Noneを返す（サーバ側での待機は行わない。呼び出し側のワーカーループが
        # time.sleep()でポーリング間隔を制御する）。
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            row = db.execute(text(_POLL_SELECT_SQL)).mappings().first()
            if row is None:
                db.commit()
                return None
            db.execute(text(_POLL_CLAIM_SQL), {'id': row['id']})
            db.commit()
            payload = {
                'job_id': str(row['job_id']),
                'identifier': str(row['identifier']),
                'job_kind': row['job_kind'],
                's3_bucket': row['s3_bucket'],
                's3_key': row['s3_key'],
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

    def nack(self, job: Job) -> bool:
        """失敗したジョブを再試行待ちに戻す。

        Returns:
            試行回数が上限に達し、ジョブを`failed`にした（もう再試行しない）ならTrue。
        """
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            new_status = db.execute(
                text(_NACK_SQL), {'id': job.handle, 'max_attempts': self._max_attempts}
            ).scalar()
            db.commit()
            return new_status == 'failed'
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
