-- Docker Compose環境用のPostgres初期化スクリプト。
-- postgres公式イメージの docker-entrypoint-initdb.d 機構により、コンテナ初回起動時
-- （データボリュームが空の場合のみ）に、POSTGRES_DB（gen2go本体用DB）へ接続した状態で
-- 一度だけ実行される。
--
-- Gen2Goは「本体用DB」と「gen2go_ks（ベクトルストア用DB）」の2つのデータベースを使う。
-- ここではPOSTGRES_DB環境変数で自動作成される1つ目のDB（本体用）に加えて、
-- core/indexer・core/apiが使うベクトルストア用DB(gen2go_ks)を作成する。

-- gen2go本体用DB（接続先、POSTGRES_DB）側。KVStoreのPostgres backend
-- （job_statuses/generation_logs/message_histories）やindexer_jobsキューテーブルが
-- 同居するため、念のためこちらにもvector拡張を有効化しておく（現状は未使用だが
-- 将来の一体化を妨げないため）。
CREATE EXTENSION IF NOT EXISTS vector;

CREATE DATABASE gen2go_ks;

-- pgvector拡張は各データベースに対して個別に有効化が必要。
-- LlamaIndexのPGVectorStoreは初回書き込み時に自動でCREATE EXTENSIONを試みるが、
-- 権限まわりの差異で失敗するケースを避けるため、ここで明示的に有効化しておく。
\connect gen2go_ks
CREATE EXTENSION IF NOT EXISTS vector;

-- ナレッジストアのハイブリッド検索（LlamaIndexのPGVectorStore、hybrid_search=True）は、
-- 全文検索の言語設定にKnowledgeStore.text_search_config（既定'japanese'）を使う。
-- 素のPostgreSQLには'japanese'がないため、'simple'を複製して作る。'simple'は空白・記号で
-- 区切るだけなので日本語の全文検索の精度は低いが、検索の中心はベクトル検索のため動作する。
-- 既存のデータベースには、core/indexerがベクトルストアの準備時に同じものを作る。
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'japanese') THEN
        CREATE TEXT SEARCH CONFIGURATION japanese (COPY = simple);
    END IF;
END
$$;
