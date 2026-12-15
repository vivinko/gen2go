# 手動作成: Postgresベースの生成ログテーブル。
#
# core/api（LogUtil経由）・console-app（console/utils.py・console/views/log.py）・
# core/batch-dispatcher（dispatcher.py・chat_log_analytics_worker.py）が、
# このテーブルを共通の GenerationLogStore
# （platform/gen2go_platform/kvstore/generation_log_store.py）経由で使う。
#
# 主キーは prompt_identifier + generated_at。検索に使う列には複合インデックスを張る:
#   - group_id + generated_at
#   - prompt_identifier + lookup_key
#   - prompt_user_identifier + generated_at
# session_idは専用列・インデックスを作らない（payload JSONB内に入る）。
#
# indexer_jobs（0074）・job_statuses（0075）・message_histories（0076）と
# 同様、対応するDjangoモデルは意図的に作成せず、各サービスは
# GenerationLogStore経由でSQLAlchemyの生SQLとして直接アクセスする想定。

from django.db import migrations

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS generation_logs (
    prompt_identifier UUID NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL,
    lookup_key TEXT,
    group_id INTEGER,
    prompt_user_identifier TEXT,
    payload JSONB NOT NULL,
    PRIMARY KEY (prompt_identifier, generated_at)
);
CREATE INDEX IF NOT EXISTS idx_generation_logs_group
    ON generation_logs (group_id, generated_at);
CREATE INDEX IF NOT EXISTS idx_generation_logs_lookup
    ON generation_logs (prompt_identifier, lookup_key)
    WHERE lookup_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_generation_logs_user_session
    ON generation_logs (prompt_user_identifier, generated_at)
    WHERE prompt_user_identifier IS NOT NULL;
"""

DROP_SQL = """
DROP INDEX IF EXISTS idx_generation_logs_user_session;
DROP INDEX IF EXISTS idx_generation_logs_lookup;
DROP INDEX IF EXISTS idx_generation_logs_group;
DROP TABLE IF EXISTS generation_logs;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0076_message_histories_table'),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
