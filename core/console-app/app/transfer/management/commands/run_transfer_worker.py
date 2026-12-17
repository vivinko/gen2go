"""グループのエクスポート・インポートのジョブを処理する常駐ワーカー。

待機中のジョブを1件ずつ取り出して処理する。あわせて、保存期限を過ぎたエクスポート
ファイルの削除と、中断したジョブの後始末を定期的に行う。
"""

import logging
import signal
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from transfer import jobs

logger = logging.getLogger(__name__)

POLL_INTERVAL = 5.0
MAINTENANCE_INTERVAL = 300.0


class Command(BaseCommand):
    help = 'グループのエクスポート・インポートのジョブを処理する（常駐）'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='待機中のジョブがなくなったら終了する')

    def handle(self, *args, **options):
        self._stopping = False
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        once = options['once']
        last_maintenance = 0.0
        self.stdout.write('transfer worker started')
        while not self._stopping:
            close_old_connections()
            now = time.monotonic()
            if now - last_maintenance >= MAINTENANCE_INTERVAL:
                last_maintenance = now
                self._maintenance()
            job = jobs.claim_next_job()
            if job is None:
                if once:
                    break
                self._sleep(POLL_INTERVAL)
                continue
            logger.info('data transfer job %s (%s) started', job.identifier, job.kind)
            jobs.run_job(job)
            logger.info('data transfer job %s finished', job.identifier)
        self.stdout.write('transfer worker stopped')

    def _maintenance(self):
        try:
            stale = jobs.fail_stale_jobs()
            expired = jobs.expire_old_exports() + jobs.expire_old_imports()
            if stale or expired:
                logger.info('marked %d stale jobs as failed, removed %d expired files', stale, expired)
        except Exception:
            logger.exception('transfer worker maintenance failed')

    def _stop(self, signum, frame):
        # 処理中のジョブは最後まで続け、次のジョブを取らずに終わる
        self._stopping = True

    def _sleep(self, seconds):
        end = time.monotonic() + seconds
        while not self._stopping and time.monotonic() < end:
            time.sleep(0.5)
