# 設定（環境変数）

Docker Composeで動かす場合、設定はすべて `deploy/docker-compose/.env` に書きます。
`deploy/docker-compose/init-env.sh` を実行すると、`.env.example` から `.env` を作り、必須の秘密鍵とパスワードを生成します。

- **自動**: 値を書かなければ、ほかの設定から組み立てるか、既定値を使います。
- **未設定なら非表示**: 値を書かなければ、その項目（リンクやメニュー）を画面に出しません。

`docker-compose.yml` は、`.env` の値を各サービスに渡します。Compose 以外で動かす場合は、各サービスに同じ名前の環境変数を渡してください。

## 1. 必須

| 変数 | 説明 |
|---|---|
| `DJANGO_SECRET_KEY` | Djangoの秘密鍵（32文字以上）。セッションの署名と、チャットのユーザー識別キー（userKey）の生成に使います。変えると全員がログアウトし、過去の会話とユーザーの紐付けが外れます。 |
| `DJANGO_SERIALIZE_KEY` | セッションに保存する「使用中のグループ」を暗号化するFernet鍵。 |
| `MANAGEMENT_API_KEY` | api から console-app の管理API（`/api/*.json`）を呼ぶときの共有キー（32文字以上）。システムメッセージの `%user_name` / `%user_email` の置き換えに使います。32文字未満なら、管理APIはすべてのリクエストを拒否します。 |
| `PG_PASSWORD` | PostgreSQLのパスワード。初回起動（ボリューム作成）後に変えても反映されません。 |
| `MINIO_ROOT_PASSWORD` | MinIOのパスワード。初回起動後に変えても反映されません。 |
| `ADMIN_PASSWORD` | 初回起動時に作る管理者ユーザー `admin` のパスワード。`admin` がすでにいる場合は何もしません。作成後は消してかまいません。 |

生成コマンドの例:

```sh
python3 -c "import secrets; print(secrets.token_urlsafe(50))"                                  # DJANGO_SECRET_KEY
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"       # DJANGO_SERIALIZE_KEY
python3 -c "import secrets; print(secrets.token_urlsafe(32))"                                  # MANAGEMENT_API_KEY
```

## 2. LLM・検索プロバイダー

使うプロバイダーの分だけ設定します。未設定でもサーバーは起動しますが、そのプロバイダーのモデルやツールを使うと、その呼び出しがエラーになります。

| 変数 | 用途 |
|---|---|
| `OPENAI_API_KEY` | OpenAIのモデル、画像生成、埋め込み（ナレッジストアの既定の埋め込みモデル） |
| `ANTHROPIC_API_KEY` | Claude |
| `GOOGLE_API_KEY` | Gemini、画像生成 |
| `AZURE_OPENAI_API_KEY` / `AZURE_OPENAI_ENDPOINT` | Azure OpenAI |
| `GROQ_API_KEY` | Groq |
| `COHERE_API_KEY` | Cohereの埋め込み |
| `TAVILY_API_KEY` | プロンプトのツール「Web検索（Tavily）」 |
| `GOOGLE_CSE_ID` / `GOOGLE_CSE_API_KEY` | プロンプトのツール「Web検索（Google）」 |
| `RAG_HELPER_MODEL` | RAG検索の補助（会話の要約・クエリ拡張・再ランキング・メタデータフィルタの抽出）に使うOpenAIのモデル。既定は `gpt-6-luna`。 |
| `RAG_HELPER_REASONING_EFFORT` | 上のモデルの推論の強さ（`none` / `low` / `medium` / `high` など）。既定は `none`。推論モデル以外を使う場合は空にしてください。 |
| `RAG_HELPER_TEMPERATURE` | 上のモデルのtemperature。既定は空で、送りません。temperatureを受け付けるモデルを使う場合だけ設定してください（例: `0`）。 |
| `CHAT_ANALYTICS_MODEL` / `CHAT_ANALYTICS_REASONING_EFFORT` / `CHAT_ANALYTICS_TEMPERATURE` | チャット分析（キーワード・トピックの抽出）に使うOpenAIのモデルと、その推論の強さ・temperature。既定と考え方は `RAG_HELPER_*` と同じです。 |
| `SEED_AI_MODELS` | `1`（既定）なら、初回起動時（AIモデルが未登録のとき）に初期のAIモデルを登録します。`0` なら登録しません。 |

AIモデルの一覧は、別の環境との間でファイルに書き出し・取り込みができます。モデルのidは、プロンプトなどから参照されるため、取り込むときもそのまま保ちます。各環境で追加したモデルのidは200から振られます。

```sh
# 書き出す
docker compose exec console-app python manage.py export_ai_models -o /tmp/ai_models.json
# 取り込む（--dry-run で内容を確かめてから実行する。--update を付けると、同じモデルの差分も上書きする）
docker compose exec console-app python manage.py import_ai_models /tmp/ai_models.json --dry-run
```

取り込み先に同じidの別のモデルがある場合は、何も取り込まずに止まります。

AIモデルの「オプション」は、OpenAI・Anthropic・Googleで共通の形式（JSON）で書きます。推論の強さ（`reasoning`）・temperatureを送るか・組み込みのWeb検索・構造化出力を指定でき、各プロバイダーのパラメーターに変換されます。書き方は管理画面（Django Admin）のAIモデルの編集画面に表示されます。

新しいモデルは、[LiteLLM](https://github.com/BerriAI/litellm) が公開しているモデルの一覧（価格・対応機能）から追加できます。価格・画像やPDFへの対応・オプションは一覧から作られます。追加した後、表示名などは管理画面で調整できます。

```sh
# 追加できるモデルを表示する（--provider openai / anthropic / gemini / cohere、--type llm / embedding / image で絞り込める）
docker compose exec console-app python manage.py litellm_models list --provider anthropic
# 左端のキーを指定して追加する（--dry-run で内容を確かめられる）
docker compose exec console-app python manage.py litellm_models add claude-opus-5-5 --name "Claude Opus 5.5"
# 登録済みのモデルの提供終了（予定）・後継モデル・価格の変更を確かめる
docker compose exec console-app python manage.py litellm_models check
```

初期のAIモデルのうち、提供が終了したモデルは無効にしてあります。後継のモデル（例: `claude-sonnet-5-5`、`gemini/gemini-3.5-flash-lite`、`gpt-image-2.6-sunburst`）が必要なら、`litellm_models check` で確かめてから `add` で追加してください。

一覧はGitHubから読みます。インターネットに出られない環境では、一覧のファイル（`model_prices_and_context_window.json`）を持ち込み、`--file` で指定してください。

## 3. 公開するドメイン・URL

サーバーに置いてドメインで公開する手順は [deployment.md](deployment.md) を参照してください。

| 変数 | 既定値 | 説明 |
|---|---|---|
| `GEN2GO_DOMAIN` | なし | 公開するドメイン（例: `gen2go.example.jp`）。設定すると、`https://console.<ドメイン>`（管理）・`https://apps.<ドメイン>`（利用者向け）・`https://api.<ドメイン>`（API）の3つのURLになり、下の各URLもこの値から決まります。未設定なら、このマシンだけで使う構成（`http://console.localhost:<CONSOLE_PORT>` など）になります。 |
| `COMPOSE_PROFILES` | なし | `caddy` を入れると、同梱のCaddyが80/443番で受けて、HTTPSの証明書を自動で取得します（`GEN2GO_DOMAIN` が必要）。HestiaCPなど別のリバースプロキシを使う場合は空にします。 |
| `PRODUCTION_HOST` | 自動 | console./apps. の親になるホスト。未設定なら `GEN2GO_DOMAIN`、それも未設定なら `localhost:<CONSOLE_PORT>`。 |
| `CONSOLE_ROOT` | 自動 | ブラウザから見たコンソールのURL。チャットの参照ドキュメントのリンク先や、メールの署名に使います。未設定なら `http://console.<PRODUCTION_HOST>`（`DJANGO_ENV=production` のときは `https`）。 |
| `API_ROOT` | 自動 | ブラウザから見た api のURL。チャットウィジェットと gen2go.js の接続先、生成画像のURLに使います。未設定なら `https://api.<GEN2GO_DOMAIN>`、`GEN2GO_DOMAIN` も未設定なら `http://localhost:<API_PORT>`。 |
| `CHAT_WIDGET_BASE_URL` | 自動 | ブラウザから見た chat-widget のURL。未設定なら `https://api.<GEN2GO_DOMAIN>/chat-widget`、`GEN2GO_DOMAIN` も未設定なら `http://localhost:<CHAT_WIDGET_PORT>`。 |
| `DEFAULT_ALLOW_ORIGINS` | 自動 | api がCORSで常に許可するオリジン（カンマ区切り）。未設定なら、コンソールのホストの console./apps.（http と https）を許可します。外部サイトに埋め込む場合は、プロンプトの「許可ドメイン」に追加してください。 |
| `DJANGO_ENV` | 自動 | `production` にすると、リバースプロキシの `X-Forwarded-Proto` ヘッダーの信頼、HTTPSへのリダイレクト、Cookieの Secure 属性を有効にします。`GEN2GO_DOMAIN` を設定していれば既定で `production` です。 |

チャットウィジェットは、アセットのURLを読み込み元から自動で決めます。接続先は呼び出し側が渡します。そのため、ホスト名を変えてもイメージを作り直す必要はありません。

生成画像は api が中継して返します（`https://api.<ドメイン>/<プロンプト識別子>/images/<ファイル名>`）。MinIO を外部に公開する必要はありません。

## 4. ポート

| 変数 | 既定値 | 説明 |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | 各サービスのポートを公開するアドレス。既定では、このマシンの中からだけ接続できます。`0.0.0.0` にすると外から直接接続できてしまうので、通常は変えないでください。 |
| `CONSOLE_PORT` | `8000` | console-app |
| `API_PORT` | `8080` | api |
| `CHAT_WIDGET_PORT` | `8081` | chat-widget |
| `PG_PORT` | `5432` | PostgreSQL |
| `MINIO_API_PORT` / `MINIO_CONSOLE_PORT` | `9000` / `9001` | MinIO |
| `HTTP_PORT` / `HTTPS_PORT` | `80` / `443` | 同梱のCaddyが受けるポート（外部に公開されます） |

## 5. ブランド・運営者情報

すべて任意です。「Gen2Go」の名称とロゴの扱いは [TRADEMARKS.md](../TRADEMARKS.md) を参照してください。改変したものを配布・提供する場合は、`BRAND_NAME`・`BRAND_LOGO_URL`・`BRAND_FAVICON_URL` を独自のものにしてください。

| 変数 | 未設定のとき | 使われる場所 |
|---|---|---|
| `BRAND_NAME` | `Gen2Go` | 画面のタイトル・ナビゲーション、メールの件名と署名、APIドキュメントのタイトル |
| `BRAND_LOGO_URL` | 同梱のロゴ | ログイン画面のロゴ |
| `BRAND_FAVICON_URL` | 同梱のファビコン | ファビコン |
| `COMPANY_NAME` / `COMPANY_URL` | 非表示 | フッターの著作権表示、メールの署名。運営者としての著作権表示で、Gen2Go本体のライセンス（Apache-2.0）とは別のものです。 |
| `WEBSITE_URL` | 非表示 | メニュー「サービス紹介ページ」、ログイン画面のロゴのリンク、メールの署名 |
| `DOCS_URL` | 非表示 | メニュー「操作方法・便利な使い方」 |
| `STATUS_PAGE_URL` | 非表示 | メニュー「サービス提供状況」 |
| `PRIVACY_POLICY_URL` / `TERMS_OF_SERVICE_URL` | 非表示 | フッター。設定すると、新規登録時に同意のチェックを求めます。 |
| `CONTACT_URL` | ボタンを無効化 | 料金プラン画面の「お問い合わせ」（SaaS機能） |
| `KINTONE_PLUGIN_URL` / `WORDPRESS_CHAT_PLUGIN_URL` | 非表示 | プロンプトの「使い方」画面に出す、プラグインのダウンロードリンク |
| `SUPPORT_CHAT_PROMPT_IDENTIFIER` | 非表示 | コンソール右下のサポートチャットに使うプロンプトの識別子 |

フッターには、上の設定に関係なく「Powered by Gen2Go」（このリポジトリへのリンク）が表示されます。`BRAND_NAME` を変えても、この表示は変わりません。

## 6. メール

| 変数 | 既定値 | 説明 |
|---|---|---|
| `SMTP_SERVER` | なし | 空なら、メールを送らずに内容を console-app のログに出します。パスワードリセット・招待・メールアドレスの確認・「サポートへのお問い合わせ」を使うには設定してください。空の場合、「サポートへのお問い合わせ」はメニューに表示しません。 |
| `SMTP_PORT` | `587` | |
| `SMTP_SECURITY` | `starttls` | `starttls` / `ssl`（465番）/ `none` |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | なし | |
| `FROM_EMAIL` | `noreply@localhost` | 送信元アドレス |
| `SUPPORT_EMAIL_TO` | `FROM_EMAIL` | 「サポートへのお問い合わせ」の宛先（カンマ区切り） |
| `SUPPORT_EMAIL_FROM` | `FROM_EMAIL` | 「サポートへのお問い合わせ」の送信元 |
| `ACCOUNT_EMAIL_VERIFICATION` | `none`（Compose） | `mandatory`（確認するまでログイン不可）/ `optional` / `none`。SMTPを設定していない場合は `none` にしてください。 |
| `ADMIN_EMAIL` | なし | `admin` のメールアドレス。設定すると確認済みとして登録します。 |

## 7. その他

| 変数 | 既定値 | 説明 |
|---|---|---|
| `DJANGO_DEBUG` | `0` | `1` のときだけデバッグ表示を有効にします。外部に公開する環境では有効にしないでください。 |
| `RECAPTCHA_PUBLIC_KEY` / `RECAPTCHA_PRIVATE_KEY` | なし | 新規登録画面のGoogle reCAPTCHA v3。両方を設定したときだけ有効です。 |
| `RECAPTCHA_REQUIRED_SCORE` | `0.85` | reCAPTCHAの合格スコア |
| `GRAVATAR_ENABLED` | `0` | `1` ならプロフィール画像にGravatarを使います（メールアドレスのハッシュが外部に送られます）。 |
| `PG_DATABASE` / `PG_USER` | `gen2go` | PostgreSQLのDB名・ユーザー名。ベクトルストア用のDB `gen2go_ks` は自動で作られます。 |
| `MINIO_ROOT_USER` | `gen2go` | MinIOのユーザー名 |
| `S3_BUCKET_NAME` | `gen2go-knowledge` | ナレッジドキュメントと生成画像を保存するバケット |
| `SAAS_FEATURES_ENABLED` | `0` | SaaS運営向けの機能（料金プラン・代理店・運営者向け管理画面・ドキュメントメニューの「モデルごとの消費クレジット」）。console-app・api・worker・batch-dispatcherに同じ値が渡ります。通常は `0` のままにしてください。 |
| `TRANSFER_EXPORT_RETENTION_DAYS` | `7` | グループのエクスポートファイル（グループ設定の「エクスポート」）と、インポートで取り込まなかったZIPを保存しておく日数。過ぎると `transfer-worker` が削除します。ファイルは `S3_BUCKET_NAME` のバケットの `exports/` に置かれます。 |
| `TRANSFER_IMPORT_MAX_SIZE_MB` | `2048` | グループ設定の「インポート」でアップロードできるZIPの大きさの上限（MB） |
| `BACKUP_DIR` / `BACKUP_RETENTION_DAYS` | `./backups` / `7` | `backup.sh` の保存先と保持日数（[BACKUP.md](../deploy/docker-compose/BACKUP.md)） |
