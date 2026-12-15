"""インデックス作成の常駐ポーリングワーカー。

`PostgresIndexJobQueue`（indexer_jobsテーブル）をポーリングし、取り出したジョブを
indexer_core.process_job()で処理する。
"""

import logging
import time

from environment.database import SessionLocal
from environment.config import settings
from gen2go_platform.queue.postgres import PostgresIndexJobQueue
from indexer_core import process_job

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('gen2go-indexer.worker')

POLL_INTERVAL_SECONDS = 5


def run() -> None:
    queue = PostgresIndexJobQueue(db_session_factory=SessionLocal)
    logger.info('gen2go-indexer worker started (Postgres queue, poll interval=%ss)', POLL_INTERVAL_SECONDS)

    # 既存の'japanese'のナレッジストアの全文検索を、日本語bigramの生成列に作り直す
    # （冪等）。失敗してもワーカーは続行する。
    try:
        from indexer.llama_index_indexer import migrate_all_japanese_stores
        migrate_all_japanese_stores()
    except Exception:
        logger.exception('failed to migrate knowledge store full-text search to japanese bigram')

    while True:
        try:
            job = queue.poll()
        except Exception:
            logger.exception('failed to poll indexer_jobs, will retry after backoff')
            time.sleep(POLL_INTERVAL_SECONDS)
            continue

        if job is None:
            time.sleep(POLL_INTERVAL_SECONDS)
            continue

        logger.info('processing job: %s', job.payload)
        try:
            result = process_job(job.payload)
            logger.info('job finished: payload=%s result=%s', job.payload, result)
            queue.ack(job)
        except Exception:
            # process_job()は処理中の例外を内部で扱う（indexer_core.py参照）。
            # ここに到達するのは、payloadの形式異常や
            # DB接続断など、ジョブ単位の処理に入る前の想定外の失敗のみ。
            logger.exception('unexpected error while processing job, will nack: %s', job.payload)
            queue.nack(job)


if __name__ == '__main__':
    run()
