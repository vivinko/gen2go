"""generation_logs テーブルのリポジトリ（PostgreSQL）。

core/api（`util/log_util.py`の`LogUtil`）、console-app（`core/generation_log_store.py`）、
core/batch-dispatcher（`dispatcher.py`/`chat_log_analytics_worker.py`）の
生成ログの読み書きを、この`GenerationLogStore`に一本化している。

PostgreSQLスキーマ（console-appのマイグレーション0077_generation_logs_tableで作成）:

    CREATE TABLE generation_logs (
        prompt_identifier UUID NOT NULL,
        generated_at TIMESTAMPTZ NOT NULL,
        lookup_key TEXT,
        group_id INTEGER,
        prompt_user_identifier TEXT,
        payload JSONB NOT NULL,
        PRIMARY KEY (prompt_identifier, generated_at)
    );

グループ別・lookup_key・ユーザー別の検索には、それぞれ
`group_id`・`lookup_key`・`prompt_user_identifier`列の複合インデックスを使う。
`session_id`は専用列を持たず、`payload`内にだけ保持する。
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Callable, Optional


def _strip_nul(value: Any) -> Any:
    """文字列からNUL文字（U+0000）を取り除く。PostgreSQLのTEXT・JSONBには入れられないため。"""
    if isinstance(value, str) and '\x00' in value:
        return value.replace('\x00', '')
    return value


def _to_json_serializable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, str):
        # 添付したPDFから取り出した文字列などに含まれることがある
        return _strip_nul(value)
    if isinstance(value, dict):
        return {_strip_nul(key): _to_json_serializable(val) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json_serializable(item) for item in value]
    return value


def _json_dumps(value: Any) -> str:
    try:
        return json.dumps(_to_json_serializable(value), ensure_ascii=False, separators=(',', ':'))
    except Exception:
        return json.dumps(str(value), ensure_ascii=False)


def _coerce_jsonb(value: Any) -> dict:
    """psycopg2はJSONB列を自動でdictへ変換するが、文字列で返るドライバ/テスト
    ダブルでも動くよう、文字列であればjson.loadsする。"""
    if isinstance(value, dict):
        return value
    return json.loads(value)


class GenerationLogStore:
    """generation_logs（PostgreSQLテーブル）のリポジトリ。

    Args:
        db_session_factory: 呼ぶたびに新しいSQLAlchemy Sessionを返すcallable
            （例: `SessionLocal`）。
    """

    def __init__(self, *, db_session_factory: Callable[[], Any]) -> None:
        if db_session_factory is None:
            raise ValueError('db_session_factory の指定が必須です。')
        self._db_session_factory = db_session_factory

    # ----------------------------
    # Write
    # ----------------------------
    def put_log(self, generation_log: dict) -> None:
        """1件の生成ログを保存する（同じ主キーがあれば上書きする）。

        `generation_log`は呼び出し元（LogUtil等）が組み立てた完全な辞書
        （`prompt_identifier`/`generated_at`を必須キーとして含む）。
        """
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            db.execute(
                text(
                    """
                    INSERT INTO generation_logs
                        (prompt_identifier, generated_at, lookup_key, group_id, prompt_user_identifier, payload)
                    VALUES
                        (CAST(:prompt_identifier AS UUID), CAST(:generated_at AS TIMESTAMPTZ),
                         :lookup_key, :group_id, :prompt_user_identifier, CAST(:payload AS JSONB))
                    ON CONFLICT (prompt_identifier, generated_at) DO UPDATE
                    SET lookup_key = EXCLUDED.lookup_key,
                        group_id = EXCLUDED.group_id,
                        prompt_user_identifier = EXCLUDED.prompt_user_identifier,
                        payload = EXCLUDED.payload
                    """
                ),
                {
                    'prompt_identifier': generation_log.get('prompt_identifier'),
                    'generated_at': generation_log.get('generated_at'),
                    'lookup_key': _strip_nul(generation_log.get('lookup_key')),
                    'group_id': generation_log.get('group_id'),
                    'prompt_user_identifier': _strip_nul(generation_log.get('prompt_user_identifier')),
                    'payload': _json_dumps(generation_log),
                },
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    # ----------------------------
    # Read: primary key
    # ----------------------------
    def get_item(self, prompt_identifier: str, generated_at: str) -> Optional[dict]:
        """主キー（prompt_identifier + generated_at）で1件取得する。"""
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            row = db.execute(
                text(
                    'SELECT payload FROM generation_logs '
                    'WHERE prompt_identifier = CAST(:pid AS UUID) AND generated_at = CAST(:gat AS TIMESTAMPTZ)'
                ),
                {'pid': str(prompt_identifier), 'gat': generated_at},
            ).fetchone()
        finally:
            db.close()
        return _coerce_jsonb(row[0]) if row is not None else None

    # ----------------------------
    # Read: query by prompt_identifier (primary key range)
    # ----------------------------
    def query_by_prompt(
        self,
        prompt_identifier: str,
        start: str,
        end: str,
        *,
        scan_forward: bool = False,
        limit: Optional[int] = None,
        mode: Optional[str] = None,
    ) -> list[dict]:
        """主キーの範囲クエリ（`generated_at` between start/end）。

        `mode`（'simple'|'with_messages'|'all'|None）は呼び出し側との互換のため
        受け付けるが、常に完全なレコードを返す。
        """
        return self._query(
            'prompt_identifier = CAST(:pid AS UUID)',
            {'pid': str(prompt_identifier)},
            start,
            end,
            scan_forward=scan_forward,
            limit=limit,
        )

    # ----------------------------
    # Read: query by groupIndex
    # ----------------------------
    def query_by_group(
        self,
        group_id: int,
        start: str,
        end: str,
        *,
        mode: Optional[str] = None,
    ) -> list[dict]:
        # modeはquery_by_promptと同じく互換のためだけに受け付ける。
        return self._query(
            'group_id = :group_id',
            {'group_id': group_id},
            start,
            end,
            scan_forward=False,
            limit=None,
        )

    # ----------------------------
    # Read: query by userSessionIndex
    # ----------------------------
    def query_by_user_session(self, prompt_user_identifier: str, start: str, end: str) -> list[dict]:
        return self._query(
            'prompt_user_identifier = :puid',
            {'puid': prompt_user_identifier},
            start,
            end,
            scan_forward=False,
            limit=None,
        )

    # ----------------------------
    # Read: query by lookupIndex
    # ----------------------------
    def query_by_lookup_key(self, prompt_identifier: str, lookup_key: str) -> Optional[dict]:
        from sqlalchemy import text

        db = self._db_session_factory()
        try:
            row = db.execute(
                text(
                    'SELECT payload FROM generation_logs '
                    'WHERE prompt_identifier = CAST(:pid AS UUID) AND lookup_key = :lookup_key LIMIT 1'
                ),
                {'pid': str(prompt_identifier), 'lookup_key': lookup_key},
            ).fetchone()
        finally:
            db.close()
        return _coerce_jsonb(row[0]) if row is not None else None

    # ----------------------------
    # PostgreSQL helpers
    # ----------------------------
    def _query(
        self,
        extra_where: str,
        extra_params: dict,
        start: str,
        end: str,
        *,
        scan_forward: bool,
        limit: Optional[int],
    ) -> list[dict]:
        from sqlalchemy import text

        order = 'ASC' if scan_forward else 'DESC'
        sql = (
            f'SELECT payload FROM generation_logs '
            f'WHERE {extra_where} '
            f'AND generated_at BETWEEN CAST(:start AS TIMESTAMPTZ) AND CAST(:end AS TIMESTAMPTZ) '
            f'ORDER BY generated_at {order}'
        )
        params = dict(extra_params)
        params['start'] = start
        params['end'] = end
        if limit:
            sql += ' LIMIT :limit'
            params['limit'] = limit

        db = self._db_session_factory()
        try:
            rows = db.execute(text(sql), params).fetchall()
        finally:
            db.close()
        return [_coerce_jsonb(row[0]) for row in rows]
