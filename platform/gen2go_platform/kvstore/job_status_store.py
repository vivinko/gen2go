"""job_statuses テーブルのリポジトリ（PostgreSQL）。

`JobStatusStore`は put_status/get_status/put_event/list_events/append_progress_log
の5メソッドを持つ。

PostgreSQLスキーマ（console-appのマイグレーション0075_job_statuses_tableで作成）は、
ステータスとイベントを1つのテーブルに入れる設計（主キー job_id + item_key）:

    CREATE TABLE job_statuses (
        job_id TEXT NOT NULL,
        item_key TEXT NOT NULL,      -- 'status' または 'event#<timestamp>'
        identifier TEXT NOT NULL,
        item JSONB NOT NULL,         -- ステータス/イベントの全フィールド
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (job_id, item_key)
    );

`item_key`はISO8601形式のタイムスタンプを含むため、文字列として辞書順に
並べても時系列順になる（`list_events`で`ORDER BY item_key ASC`を使う根拠）。

呼び出し側（core/api/app/util/job_status_store.py）は、このクラスに
`db_session_factory`を渡して薄くラップし、`JobStatusStore()`という
引数なしの呼び出し規約を維持している。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional


STAGE_DEFINITIONS: dict[str, dict[str, Any]] = {
    'queued': {'label': 'キュー待ち', 'ordinal': 0},
    'planning': {'label': '調査計画立案', 'ordinal': 1},
    'researching': {'label': '情報収集中', 'ordinal': 2},
    'synthesizing': {'label': 'レポート生成中', 'ordinal': 3},
    'finalizing': {'label': '最終処理中', 'ordinal': 3},
    'completed': {'label': '完了', 'ordinal': 4},
    'failed': {'label': '失敗', 'ordinal': 4},
    'cancelled': {'label': 'キャンセル', 'ordinal': 4},
}
STAGE_TOTAL = 4


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class JobStatusRecord:
    job_id: str
    identifier: str
    status: str
    stage_code: str
    stage_label: Optional[str] = None
    stage_ordinal: Optional[int] = None
    stage_total: Optional[int] = None
    progress: Optional[int] = None
    status_message: Optional[str] = None
    result_lookup_key: Optional[str] = None
    generated_at: Optional[str] = None
    estimated_completion_at: Optional[str] = None
    poll_after_seconds: Optional[int] = None
    updated_at: Optional[str] = None
    error: Optional[dict[str, Any]] = None


def _coerce_jsonb(value: Any) -> dict[str, Any]:
    """psycopg2はJSONB列を自動でdictへ変換するが、文字列で返るドライバ/テスト
    ダブルでも動くよう、文字列であればjson.loadsする。"""
    if isinstance(value, dict):
        return value
    return json.loads(value)


class JobStatusStore:
    """job_statuses（PostgreSQLテーブル）のリポジトリ。

    Args:
        db_session_factory: 呼ぶたびに新しいSQLAlchemy Sessionを返すcallable
            （例: `SessionLocal`）。
    """

    def __init__(self, *, db_session_factory: Callable[[], Any]) -> None:
        if db_session_factory is None:
            raise ValueError('db_session_factory の指定が必須です。')
        self._db_session_factory = db_session_factory

    # ----------------------------
    # Status items
    # ----------------------------
    def put_status(
        self,
        *,
        job_id: str,
        identifier: str,
        status: str,
        stage_code: str,
        stage_label: Optional[str],
        stage_ordinal: Optional[int],
        stage_total: Optional[int],
        progress: Optional[int],
        status_message: Optional[str],
        result_lookup_key: Optional[str],
        generated_at: Optional[str] = None,
        estimated_completion_at: Optional[str] = None,
        poll_after_seconds: Optional[int] = None,
        error: Optional[dict[str, Any]] = None,
        updated_at: Optional[str] = None,
    ) -> None:
        item: dict[str, Any] = {
            'job_id': job_id,
            'item_key': 'status',
            'identifier': identifier,
            'status': status,
            'stage_code': stage_code,
            'updated_at': updated_at or _utcnow_iso(),
        }
        if stage_label is not None:
            item['stage_label'] = stage_label
        if stage_ordinal is not None:
            item['stage_ordinal'] = stage_ordinal
        if stage_total is not None:
            item['stage_total'] = stage_total
        if progress is not None:
            item['progress'] = progress
        if status_message is not None:
            item['status_message'] = status_message
        if result_lookup_key is not None:
            item['result_lookup_key'] = result_lookup_key
        if generated_at is not None:
            item['generated_at'] = generated_at
        if estimated_completion_at is not None:
            item['estimated_completion_at'] = estimated_completion_at
        if poll_after_seconds is not None:
            item['poll_after_seconds'] = poll_after_seconds
        if error is not None:
            item['error'] = error

        self._put_item(item)

    def get_status(self, job_id: str, identifier: Optional[str] = None) -> Optional[JobStatusRecord]:
        item = self._get_item(job_id, 'status')
        if not item:
            return None
        if identifier is not None and item.get('identifier') != identifier:
            return None
        return self._record_from_item(job_id, item)

    # ----------------------------
    # Events
    # ----------------------------
    def put_event(
        self,
        *,
        job_id: str,
        identifier: str,
        stage: Optional[str],
        message: str,
        payload: Optional[dict[str, Any]] = None,
        timestamp: Optional[str] = None,
    ) -> None:
        ts = timestamp or _utcnow_iso()
        item: dict[str, Any] = {
            'job_id': job_id,
            'item_key': f'event#{ts}',
            'identifier': identifier,
            'timestamp': ts,
            'message': message,
        }
        if stage is not None:
            item['stage'] = stage
        if payload is not None:
            item['payload'] = payload

        self._put_item(item)

    def list_events(self, job_id: str, identifier: Optional[str] = None) -> list[dict[str, Any]]:
        items = self._list_events(job_id)

        results: list[dict[str, Any]] = []
        for item in items:
            if identifier is not None and item.get('identifier') != identifier:
                continue
            entry: dict[str, Any] = {
                'timestamp': item.get('timestamp'),
                'stage': item.get('stage'),
                'message': item.get('message'),
            }
            if 'payload' in item:
                entry['payload'] = item['payload']
            results.append(entry)
        return results

    # ----------------------------
    # Utilities
    # ----------------------------
    def append_progress_log(
        self,
        *,
        job_id: str,
        identifier: str,
        stage: Optional[str],
        log_entries: Iterable[dict[str, Any]],
    ) -> None:
        for entry in log_entries:
            message = entry.get('content')
            if not message:
                continue
            payload = {k: v for k, v in entry.items() if k not in ('content',)}
            self.put_event(
                job_id=job_id,
                identifier=identifier,
                stage=stage,
                message=str(message),
                payload=payload if payload else None,
                timestamp=entry.get('timestamp'),
            )

    # ----------------------------
    # PostgreSQL helpers
    # ----------------------------
    def _put_item(self, item: dict[str, Any]) -> None:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            db.execute(
                text(
                    """
                    INSERT INTO job_statuses (job_id, item_key, identifier, item, updated_at)
                    VALUES (:job_id, :item_key, :identifier, CAST(:item_json AS JSONB), now())
                    ON CONFLICT (job_id, item_key) DO UPDATE
                    SET identifier = EXCLUDED.identifier,
                        item = EXCLUDED.item,
                        updated_at = now()
                    """
                ),
                {
                    'job_id': item['job_id'],
                    'item_key': item['item_key'],
                    'identifier': item['identifier'],
                    'item_json': json.dumps(item, default=str),
                },
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _get_item(self, job_id: str, item_key: str) -> Optional[dict[str, Any]]:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            row = db.execute(
                text('SELECT item FROM job_statuses WHERE job_id = :job_id AND item_key = :item_key'),
                {'job_id': job_id, 'item_key': item_key},
            ).fetchone()
        finally:
            db.close()
        if row is None:
            return None
        return _coerce_jsonb(row[0])

    def _list_events(self, job_id: str) -> list[dict[str, Any]]:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            rows = db.execute(
                text(
                    """
                    SELECT item FROM job_statuses
                    WHERE job_id = :job_id AND item_key LIKE 'event#%'
                    ORDER BY item_key ASC
                    """
                ),
                {'job_id': job_id},
            ).fetchall()
        finally:
            db.close()
        return [_coerce_jsonb(row[0]) for row in rows]

    # ----------------------------
    # Shared helpers
    # ----------------------------
    def _record_from_item(self, job_id: str, item: dict[str, Any]) -> JobStatusRecord:
        return JobStatusRecord(
            job_id=job_id,
            identifier=item.get('identifier', ''),
            status=item.get('status', 'queued'),
            stage_code=item.get('stage_code', ''),
            stage_label=item.get('stage_label'),
            stage_ordinal=item.get('stage_ordinal'),
            stage_total=item.get('stage_total'),
            progress=item.get('progress'),
            status_message=item.get('status_message'),
            result_lookup_key=item.get('result_lookup_key'),
            generated_at=item.get('generated_at'),
            estimated_completion_at=item.get('estimated_completion_at'),
            poll_after_seconds=item.get('poll_after_seconds'),
            updated_at=item.get('updated_at'),
            error=item.get('error'),
        )
