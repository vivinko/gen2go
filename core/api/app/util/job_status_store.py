"""JobStatusStoreの薄いラッパー。

実体は gen2go_platform.kvstore.job_status_store にある。

このファイルは、`JobStatusStore()`と引数なしでインスタンス化する呼び出し規約
（routers/jobs.py）を保つため、`db_session_factory`を解決してplatform側の
実装に渡すサブクラスだけを提供する。
"""

from __future__ import annotations

from gen2go_platform.kvstore.job_status_store import (
    JobStatusStore as _JobStatusStore,
    JobStatusRecord,
    STAGE_DEFINITIONS,
    STAGE_TOTAL,
)

from database import SessionLocal

__all__ = ['JobStatusStore', 'JobStatusRecord', 'STAGE_DEFINITIONS', 'STAGE_TOTAL']


class JobStatusStore(_JobStatusStore):
    def __init__(self) -> None:
        super().__init__(db_session_factory=SessionLocal)
