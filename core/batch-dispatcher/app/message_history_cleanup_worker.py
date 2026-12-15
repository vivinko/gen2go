"""message_historiesの保持期限（既定90日）を過ぎた行の削除ジョブ。

PostgreSQLには行の有効期限（TTL）の機能がないため、core/batch-dispatcherの
cronディスパッチャー（dispatcher.py: JOB_HANDLERS）経由でこのジョブを
定期実行し、90日（既定）より古い行を削除する。

有効化するには、`batch_jobs`テーブルへ次のようなジョブ定義を追加する
（Docker Composeではbatch-seedサービスが登録する）:

    job_name:     BATCH_MESSAGE_HISTORY_CLEANUP
    handler_name: message_history_cleanup
    cron:         0 18 * * *  （UTC 18:00 = JST 3:00 相当。tz列で調整可）
    payload:      null、または {"retention_days": 90} で保持日数を上書き
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy import text

from database import SessionLocal

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

DEFAULT_RETENTION_DAYS = 90

_DELETE_SQL = """
DELETE FROM message_histories
WHERE created_at < now() - (:retention_days || ' days')::interval
"""


def _parse_payload(event: Dict[str, Any]) -> Dict[str, Any]:
    if not event:
        return {}
    if 'base_payload' in event and isinstance(event.get('base_payload'), dict):
        return event['base_payload']
    return event


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def handler(event, context):  # noqa: ANN001
    payload = _parse_payload(event or {})
    retention_days = _to_int(payload.get('retention_days')) or DEFAULT_RETENTION_DAYS

    session = SessionLocal()
    try:
        result = session.execute(text(_DELETE_SQL), {'retention_days': retention_days})
        deleted = result.rowcount
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    logger.info('message_history_cleanup: deleted=%s retention_days=%s', deleted, retention_days)
    return {'status': 'ok', 'deleted': deleted, 'retention_days': retention_days}
