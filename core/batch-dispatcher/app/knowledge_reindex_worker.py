"""ナレッジドキュメントの定期再インデックスジョブ。

console-appのナレッジ画面（console/views/knowledge.py: batch_job）で登録した
`batch_jobs`の行（handler_name='knowledge_reindex'）を、cronディスパッチャー
（dispatcher.py）がこのハンドラで実行する。ハンドラは`indexer_jobs`テーブル
（PostgresIndexJobQueue）にジョブを入れるだけで、実際のインデックス作成は
core/indexerの常駐ワーカーが行う。

ペイロードは、そのままの形と、`{'Records': [{'body': '<json>'}]}`の形の両方を受け付ける。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict

from database import SessionLocal
from gen2go_platform.queue.postgres import PostgresIndexJobQueue

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

_REQUIRED_KEYS = ('knowledge_store_identifier', 'source_type', 'job_id')


def _parse_payload(event: Dict[str, Any]) -> Dict[str, Any]:
    payload = event.get('base_payload') if isinstance(event.get('base_payload'), dict) else event
    records = payload.get('Records') if isinstance(payload, dict) else None
    if isinstance(records, list) and records:
        # {'Records': [{'body': '<json>'}]} の形
        body = records[0].get('body')
        payload = json.loads(body) if isinstance(body, str) else dict(body or {})
    return payload or {}


def handler(event, context):  # noqa: ANN001
    payload = _parse_payload(event or {})
    missing = [key for key in _REQUIRED_KEYS if not payload.get(key)]
    if missing:
        raise ValueError(f'knowledge_reindex: payload is missing {missing}')

    job = {key: str(payload[key]) for key in _REQUIRED_KEYS}
    PostgresIndexJobQueue(db_session_factory=SessionLocal).enqueue(job)
    logger.info('knowledge_reindex: enqueued %s', job)
    return {'status': 'ok', 'enqueued': job}
