"""非同期の生成ジョブを処理する常駐ポーリングワーカー。

routers/jobs.py: _enqueue_job_core()が`PostgresComputeJobQueue`（compute_jobsテーブル）に
入れたジョブをポーリングし、job_core.run_job()で処理する。core/indexer/app/worker.py
（インデックス作成の常駐ワーカー）と同じ設計。
"""

import asyncio
import logging
import time

from database import SessionLocal
from gen2go_platform.queue.compute import PostgresComputeJobQueue
from job_core import run_job

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('gen2go-api.worker_daemon')

POLL_INTERVAL_SECONDS = 5


def run() -> None:
    queue = PostgresComputeJobQueue(db_session_factory=SessionLocal)
    logger.info('gen2go-api worker daemon started (Postgres queue, poll interval=%ss)', POLL_INTERVAL_SECONDS)

    while True:
        try:
            job = queue.poll()
        except Exception:
            logger.exception('failed to poll compute_jobs, will retry after backoff')
            time.sleep(POLL_INTERVAL_SECONDS)
            continue

        if job is None:
            time.sleep(POLL_INTERVAL_SECONDS)
            continue

        logger.info('processing job: %s', job.payload)
        try:
            asyncio.run(run_job(
                job_id=job.payload['job_id'],
                identifier=job.payload['identifier'],
                s3_bucket=job.payload['s3_bucket'],
                s3_key=job.payload['s3_key'],
            ))
            logger.info('job finished: %s', job.payload)
            queue.ack(job)
        except Exception:
            # gen2go-indexerのprocess_job()と異なり、job_core.run_job()（generate()/
            # DeepResearchService.run()）は業務レベルの失敗（LLM呼び出しエラー等）も
            # 例外として送出する（実機検証で確認済み）。nack()するとジョブは即座に
            # 'pending'へ戻りqueue.poll()で再取得可能になるため、sleepを挟まないと
            # 同じ失敗ジョブを無限に再試行し続けるビジーループになる
            # （実機検証で15秒間に1000回以上再試行することを確認し、この対応を追加した）。
            logger.exception('job failed, will nack and back off: %s', job.payload)
            queue.nack(job)
            time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == '__main__':
    run()
