# 手動作成: Postgresベースのジョブキュー用テーブル。
#
# core/indexerへのインデックスジョブ投入を、このテーブル
# （SELECT ... FOR UPDATE SKIP LOCKED パターン）で行う。
# 他サービス（core/api, core/indexer）からはDjango ORMを介さず、
# SQLAlchemy等で直接アクセスする想定のため、対応するDjangoモデルは
# 意図的に作成していない（batch_jobs等とは異なる方針）。

from django.db import migrations

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS indexer_jobs (
    id BIGSERIAL PRIMARY KEY,
    knowledge_store_identifier UUID NOT NULL,
    source_type TEXT NOT NULL,
    job_id UUID NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_indexer_jobs_status_created_at
    ON indexer_jobs (status, created_at);
"""

DROP_SQL = """
DROP INDEX IF EXISTS idx_indexer_jobs_status_created_at;
DROP TABLE IF EXISTS indexer_jobs;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0073_prompt_force_rag_tool_use'),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
