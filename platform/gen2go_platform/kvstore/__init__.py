"""KVStore相当のテーブル群（PostgreSQL）。

3つのテーブルは性質が異なるため共通インターフェースは作らず、
テーブルごとに専用のリポジトリとして実装している。

- job_status_store.JobStatusStore: job_statuses
- chat_message_history.get_chat_message_history: message_histories
- generation_log_store.GenerationLogStore: generation_logs
"""
