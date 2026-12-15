# gen2go-platform

Gen2Goの各サービス（`core/console-app`・`core/api`・`core/indexer`・`core/batch-dispatcher`）が共通で使う基盤ライブラリ。オブジェクトストレージ、ジョブキュー、ジョブの状態・会話履歴・生成ログの保存を、PostgreSQLとS3互換API（MinIOなど）の上に実装している。

## 構成

```
gen2go_platform/
├── object_storage.py   # オブジェクトストレージ（S3互換API。endpoint_urlでMinIOなどに切り替え）
├── queue/               # ジョブキュー（PostgreSQLのジョブテーブル）
│   ├── base.py
│   ├── postgres.py
│   └── compute.py
└── kvstore/              # job_statuses / message_histories / generation_logs（PostgreSQL）
    ├── job_status_store.py
    ├── generation_log_store.py
    └── chat_message_history.py
```

## ローカル開発でのインストール方法

各サービスのvenv内で、そのサービスのディレクトリから相対パスでeditable installする。

```bash
# 例: core/api の venv 内で
cd core/api
source venv/bin/activate
pip install -e ../../platform
pip install -r app/requirements.txt
```

`-e`（editable install）のため、`platform/gen2go_platform/`配下のコードを変更すると、再インストールなしで各サービス側に反映される。

## Dockerビルドでの扱い

各サービスのDockerfileは、リポジトリのルートをビルドコンテキストとして使う。ビルド時は `COPY platform/ ...` → `pip install` の専用ステップでイメージに組み込む（editable installは使わない）。通常は `deploy/docker-compose/` の `docker compose up -d --build` でまとめてビルドされる。

```bash
# リポジトリのルートから個別にビルドする例（api の場合）
docker build -f core/api/app/Dockerfile -t gen2go-api:local .
```

## テスト

```bash
cd platform
pip install -e ".[dev]"
pytest
```
