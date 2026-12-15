"""Queue抽象インターフェース定義。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional


class Job:
    """キューから取り出した1件のジョブを表す軽量な入れ物。

    ack/nack に必要な内部情報（PostgresIndexJobQueueでは行ID）を
    `handle` に保持させる。
    """

    def __init__(self, payload: dict[str, Any], handle: Any):
        self.payload = payload
        self.handle = handle


class IndexJobQueue(ABC):
    """ナレッジドキュメントのインデックス投入キューの抽象インターフェース。

    実装:
    - PostgresIndexJobQueue: `SELECT ... FOR UPDATE SKIP LOCKED` パターン
    """

    @abstractmethod
    def enqueue(self, payload: dict[str, Any]) -> None:
        """ジョブをキューに投入する。"""
        raise NotImplementedError

    @abstractmethod
    def poll(self, wait_seconds: int = 20) -> Optional[Job]:
        """キューから1件取り出す。取り出せなければNoneを返す。"""
        raise NotImplementedError

    @abstractmethod
    def ack(self, job: Job) -> None:
        """処理が成功したジョブを確定（削除/完了マーク）する。"""
        raise NotImplementedError

    @abstractmethod
    def nack(self, job: Job) -> None:
        """処理が失敗したジョブを再配信可能な状態に戻す。"""
        raise NotImplementedError
