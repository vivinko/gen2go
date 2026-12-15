# 手動作成: PostgresベースのJobStatusStore用テーブル。
#
# core/apiのJobStatusStore（platform/gen2go_platform/kvstore/job_status_store.py）
# がこのテーブルを使う（job_id + item_key のシングルテーブル設計）。
# core/api側からはDjango ORMを介さずSQLAlchemyで直接アクセスする想定のため、
# indexer_jobs（0074）同様、対応するDjangoモデルは意図的に作成していない。

from django.db import migrations

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS job_statuses (
    job_id TEXT NOT NULL,
    item_key TEXT NOT NULL,
    identifier TEXT NOT NULL,
    item JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, item_key)
);
CREATE INDEX IF NOT EXISTS idx_job_statuses_events
    ON job_statuses (job_id, item_key)
    WHERE item_key LIKE 'event#%';
"""

DROP_SQL = """
DROP INDEX IF EXISTS idx_job_statuses_events;
DROP TABLE IF EXISTS job_statuses;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0074_indexer_jobs_queue_table'),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
