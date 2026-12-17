# Gen2Go

Gen2Goは、業務に生成AIを組み込むためのプラットフォームです。プロンプト・ナレッジ（RAG）・チャットをWebコンソールで管理し、APIや埋め込み用のウィジェットから呼び出せます。Docker Composeだけで、自分のサーバーで動かせます。

## 主な機能

- プロンプトの作成と管理（システムメッセージ、パラメータ、ツール、モデルの選択）
- チャット（コンソール内のチャット画面、Webサイトに埋め込めるチャットウィジェット）
- ナレッジストア（PDF・Office文書・CSV・Webページの取り込み、ベクトル検索と日本語の全文検索によるRAG）
- 文章生成API（プロンプトごとのAPIキー、ストリーミング、非同期ジョブ）と、ブラウザ用のgen2go.js
- 画像生成
- 会話履歴と生成ログ、利用状況
- グループ単位のユーザー管理と招待、ロールによる権限管理
- ログイン（ID・パスワード、Google、Microsoft、OpenID Connect）
- 複数のLLMプロバイダー（OpenAI、Anthropic、Google Gemini、Azure OpenAI など）

## 構成

| ディレクトリ | 内容 |
|---|---|
| `core/console-app` | Webコンソール（Django） |
| `core/api` | 文章生成API（FastAPI）と、非同期ジョブを処理するworker |
| `core/indexer` | ナレッジの取り込み・ベクトル化 |
| `core/batch-dispatcher` | 定期ジョブ（会話履歴の削除、チャット分析など） |
| `core/widgets/chat-widget` | 埋め込み用のチャットウィジェット（React） |
| `core/widgets/gen2go-js` | ブラウザから文章生成APIを呼ぶライブラリ |
| `platform` | 各サービスが共有する、ストレージ・キュー・KVSのライブラリ |
| `deploy/docker-compose` | Docker Composeの構成、バックアップ・復元のスクリプト |

データは、PostgreSQL（pgvector）とS3互換のオブジェクトストレージ（MinIO互換の [Silo](https://github.com/pgsty/silo)）に保存します。

## はじめかた

必要なもの: Docker（Docker Compose v2）、openssl、使うLLMプロバイダーのAPIキー。ナレッジストアを使うには、埋め込み用に `OPENAI_API_KEY` が必要です。

```sh
cd deploy/docker-compose
./init-env.sh               # .envを作り、秘密鍵とパスワードを生成する（adminのパスワードが表示される）
vi .env                     # OPENAI_API_KEY などのAPIキーを設定する
docker compose up -d --build
```

ブラウザで http://console.localhost:8000 を開き、ユーザー名 `admin` と、表示されたパスワードでログインします。

サーバーに置いてドメインで公開する場合（HTTPSを含む）は [docs/deployment.md](docs/deployment.md) を参照してください。

設定できる項目は [docs/configuration.md](docs/configuration.md) を、バックアップと復元は [deploy/docker-compose/BACKUP.md](deploy/docker-compose/BACKUP.md) を参照してください。

画面での操作方法は [操作マニュアル](docs/manual/README.md) を参照してください。

## ライセンス

[Apache License 2.0](LICENSE)。著作権表記と同梱しているソフトウェアの一覧は [NOTICE](NOTICE) にあります。

「Gen2Go」の名称とロゴは商標です。使用の方針は [TRADEMARKS.md](TRADEMARKS.md) を参照してください。改変したものを配布・提供する場合は、名称とロゴを独自のものに変えてください（環境変数 `BRAND_NAME` など）。

管理画面のテーマには [SB Admin](https://github.com/StartBootstrap/startbootstrap-sb-admin)（Start Bootstrap、MIT License、Bootstrapを含む）を同梱しています。ライセンス表記は [core/console-app/app/core/static/core/vendor/sb-admin/LICENSE](core/console-app/app/core/static/core/vendor/sb-admin/LICENSE) にあります。
