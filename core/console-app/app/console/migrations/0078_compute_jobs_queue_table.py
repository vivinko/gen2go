# 手動作成: Postgresベースの計算ジョブキュー用テーブル。
#
# core/apiへの生成ジョブ投入を、このテーブル（SELECT ... FOR UPDATE SKIP LOCKED
# パターン）で行う。indexer_jobs（0074）と同じ設計判断で、対応するDjangoモデルは
# 意図的に作成していない（core/api側からSQLAlchemyで直接アクセスする想定のため）。

from django.db import migrations

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS compute_jobs (
    id BIGSERIAL PRIMARY KEY,
    job_id UUID NOT NULL,
    identifier UUID NOT NULL,
    job_kind TEXT NOT NULL DEFAULT 'generate',
    s3_bucket TEXT NOT NULL,
    s3_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_compute_jobs_status_created_at
    ON compute_jobs (status, created_at);
"""

DROP_SQL = """
DROP INDEX IF EXISTS idx_compute_jobs_status_created_at;
DROP TABLE IF EXISTS compute_jobs;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0077_generation_logs_table'),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
