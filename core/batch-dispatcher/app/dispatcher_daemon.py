"""cronディスパッチャーの常駐ループ。

一定間隔でdispatcher.dispatch()を呼び、`batch_jobs`のうち期限が来たジョブ
（または即時実行を要求されたジョブ）をローカルのハンドラで実行する。
"""

import logging
import time

from dispatcher import dispatch

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('gen2go-batch.dispatcher_daemon')

POLL_INTERVAL_SECONDS = 60


def run() -> None:
    logger.info('gen2go-batch dispatcher daemon started (poll interval=%ss)', POLL_INTERVAL_SECONDS)
    while True:
        try:
            result = dispatch()
            logger.info('dispatch cycle result: %s', result)
        except Exception:
            logger.exception('dispatch cycle failed')
        time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == '__main__':
    run()
