"""非同期の生成ジョブを処理する常駐ポーリングワーカー。

routers/jobs.py: _enqueue_job_core()が`PostgresComputeJobQueue`（compute_jobsテーブル）に
入れたジョブをポーリングし、job_core.run_job()で処理する。core/indexer/app/worker.py
（インデックス作成の常駐ワーカー）と同じ設計。

失敗したジョブは、COMPUTE_JOB_MAX_ATTEMPTS回（初回を含む）まで再試行する。
上限に達したジョブはcompute_jobsで'failed'にし、job_statusesにも'failed'を書いて、
GET /{identifier}/jobs/{job_id}をポーリングしているクライアントに失敗を伝える。
"""

import asyncio
import logging
import time

from config import settings
from database import SessionLocal
from gen2go_platform.queue.compute import PostgresComputeJobQueue
from job_core import run_job
from util.job_status_store import JobStatusStore, STAGE_DEFINITIONS, STAGE_TOTAL

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('gen2go-api.worker_daemon')

POLL_INTERVAL_SECONDS = 5


def _max_attempts() -> int:
    try:
        value = int(settings.COMPUTE_JOB_MAX_ATTEMPTS)
    except ValueError:
        value = 0
    if value < 1:
        logger.warning('COMPUTE_JOB_MAX_ATTEMPTS=%r is invalid, using 3', settings.COMPUTE_JOB_MAX_ATTEMPTS)
        return 3
    return value


def _mark_job_failed(payload: dict, error: Exception, attempts: int) -> None:
    """再試行をあきらめたジョブを、job_statusesに'failed'として記録する。"""
    stage = STAGE_DEFINITIONS['failed']
    try:
        JobStatusStore().put_status(
            job_id=payload['job_id'],
            identifier=payload['identifier'],
            status='failed',
            stage_code='failed',
            stage_label=stage['label'],
            stage_ordinal=stage['ordinal'],
            stage_total=STAGE_TOTAL,
            progress=100,
            status_message=f'{attempts}回実行しましたが、すべて失敗しました',
            result_lookup_key=None,
            error={'type': type(error).__name__, 'message': str(error), 'attempts': attempts},
        )
    except Exception:
        logger.exception('failed to record failed status for job: %s', payload)


def run() -> None:
    max_attempts = _max_attempts()
    queue = PostgresComputeJobQueue(db_session_factory=SessionLocal, max_attempts=max_attempts)
    logger.info(
        'gen2go-api worker daemon started (Postgres queue, poll interval=%ss, max attempts=%s)',
        POLL_INTERVAL_SECONDS, max_attempts,
    )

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
        except Exception as e:
            # job_core.run_job()（generate()）は、LLM呼び出しエラーなどの失敗も例外として
            # 送出する。nack()で再試行待ちに戻ったジョブはqueue.poll()ですぐ再取得できる
            # ため、再試行の前に待たないと同じジョブを立て続けに実行してしまう。
            # 試行回数が上限に達するとnack()がジョブを'failed'にする。
            try:
                gave_up = queue.nack(job)
            except Exception:
                logger.exception('failed to nack job: %s', job.payload)
                time.sleep(POLL_INTERVAL_SECONDS)
                continue
            if gave_up:
                logger.exception('job failed %s times, giving up: %s', max_attempts, job.payload)
                _mark_job_failed(job.payload, e, max_attempts)
            else:
                logger.exception('job failed, will retry after backoff: %s', job.payload)
                time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == '__main__':
    run()
