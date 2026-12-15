# 手動作成: Postgresベースの会話履歴テーブル。
#
# core/apiのget_chat_message_history（platform/gen2go_platform/kvstore/
# chat_message_history.py）がこのテーブルを使う（1メッセージ1行、
# SQLChatMessageHistory + カスタムBaseMessageConverterの標準スキーマ）。
#
# prompt_identifier + session_id での絞り込みは
# composite_key列（'<prompt_identifier>::<session_id>'）で行う。
# prompt_identifier/session_idも可読性・将来のクエリ用に別列として保持する。
#
# indexer_jobs（0074）・job_statuses（0075）と同様、対応するDjangoモデルは
# 意図的に作成せず、core/api側からSQLAlchemy（langchain_communityの
# SQLChatMessageHistory経由）で直接アクセスする想定。
#
# 注意: このテーブルはSQLChatMessageHistory自身も初回接続時に
# `CREATE TABLE IF NOT EXISTS`相当（metadata.create_all）で自動作成するため、
# このマイグレーション未適用のままアプリを起動しても動作はする。ただし
# スキーマはマイグレーションで管理する方針（indexer_jobs/job_statuses）に
# 揃えるため、明示的に定義しておく。

from django.db import migrations

CREATE_SQL = """
CREATE TABLE IF NOT EXISTS message_histories (
    id BIGSERIAL PRIMARY KEY,
    composite_key TEXT NOT NULL,
    prompt_identifier TEXT NOT NULL,
    session_id TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_message_histories_composite_key
    ON message_histories (composite_key, id);
CREATE INDEX IF NOT EXISTS idx_message_histories_created_at
    ON message_histories (created_at);
"""

DROP_SQL = """
DROP INDEX IF EXISTS idx_message_histories_created_at;
DROP INDEX IF EXISTS idx_message_histories_composite_key;
DROP TABLE IF EXISTS message_histories;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0075_job_statuses_table'),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
