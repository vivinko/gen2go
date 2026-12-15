"""ジョブキュー（PostgreSQLジョブテーブル）。

- postgres.PostgresIndexJobQueue: indexer_jobs（ナレッジのインデックス作成）
- compute.PostgresComputeJobQueue: compute_jobs（非同期の生成ジョブ）
"""

from gen2go_platform.queue.base import IndexJobQueue

__all__ = ["IndexJobQueue"]
