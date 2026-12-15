# サーバーへの導入（ドメインで公開する）

Gen2GoをVPSなどのサーバーに置いて、自分のドメインでHTTPS公開する手順です。
このマシンだけで試す場合は [README](../README.md) の「はじめかた」を参照してください。

## URLの構成

ドメインを1つ決めると（例: `gen2go.example.jp`）、次の3つのURLで公開します。

| URL | 中身 |
|---|---|
| `https://console.<ドメイン>` | 管理画面（プロンプト・ナレッジ・ユーザーの管理） |
| `https://apps.<ドメイン>` | 利用者向けの画面（チャット・AIアプリ） |
| `https://api.<ドメイン>` | 文章生成API、gen2go.js（`/static/js/gen2go.js`）、チャットウィジェット（`/chat-widget/`）、生成画像 |

PostgreSQLとMinIOは外部に公開しません。生成画像もapiが中継して返します。

## 必要なもの

- Linuxサーバー（メモリ4GB以上を推奨。イメージのビルドにメモリを使います）
- Docker（Docker Compose v2）、git、openssl
- ドメインと、そのDNSを設定できること
- 使うLLMプロバイダーのAPIキー（ナレッジストアを使うには埋め込み用に `OPENAI_API_KEY`）

## 1. DNSを設定する

次の3つのホスト名を、サーバーのIPアドレスに向けます（Aレコード。IPv6を使う場合はAAAAレコードも）。
`*.<ドメイン>` のワイルドカードレコード1つでもかまいません。

```
console.gen2go.example.jp
apps.gen2go.example.jp
api.gen2go.example.jp
```

## 2. 設定ファイルを作る

```sh
git clone <このリポジトリのURL> gen2go
cd gen2go/deploy/docker-compose
./init-env.sh gen2go.example.jp     # .envを作り、秘密鍵とパスワードを生成する（adminのパスワードが表示される）
vi .env                             # OPENAI_API_KEY などのAPIキーを設定する
```

`init-env.sh` にドメインを渡すと、`.env` の `GEN2GO_DOMAIN` にドメインが、`COMPOSE_PROFILES` に `caddy` が入ります。
ほかのURL（APIのURL、CORSの許可オリジンなど）はドメインから自動で決まります。設定できる項目は [configuration.md](configuration.md) を参照してください。

## 3. 起動する

### 同梱のCaddyを使う場合（既定）

Caddyが80/443番で受けて、Let's Encryptの証明書を自動で取得・更新します。
サーバーの80番と443番に外から届くようにしておいてください（ファイアウォールやVPSのパケットフィルタ）。

```sh
docker compose up -d --build
```

数分後に `https://console.<ドメイン>` を開き、ユーザー名 `admin` と、表示されたパスワードでログインします。
証明書が取れない場合は `docker compose logs caddy` を確認してください（DNSがまだ反映されていない、80番に届かない、など）。

### 別のリバースプロキシ（HestiaCPなど）を使う場合

すでに80/443番を使っているWebサーバーがある場合は、Caddyを使わずに、そのWebサーバーから転送します。

```sh
./init-env.sh --no-caddy gen2go.example.jp
```

（作成済みの `.env` なら、`COMPOSE_PROFILES=` を空にします。）

Gen2Goの各サービスは、サーバーの中（127.0.0.1）の次のポートで待ち受けます。

| ホスト名 | 転送先 |
|---|---|
| `console.<ドメイン>`、`apps.<ドメイン>` | `http://127.0.0.1:8000`（`CONSOLE_PORT`） |
| `api.<ドメイン>` の `/chat-widget/` 以下 | `http://127.0.0.1:8081/`（`CHAT_WIDGET_PORT`。`/chat-widget` を取り除いて転送する） |
| `api.<ドメイン>` のそれ以外 | `http://127.0.0.1:8080`（`API_PORT`） |

リバースプロキシで必要な設定:

- `Host` ヘッダーをそのまま渡す（console と apps はホスト名で画面を切り替えます）
- `X-Forwarded-Proto` ヘッダーを渡す（Gen2GoはこれでHTTPSでのアクセスかを判断します）
- api はチャットの応答をストリーミングで返すため、バッファリングを無効にする
- ナレッジのファイルをアップロードするため、リクエストの大きさの上限を広げる

nginxの例（HTTPSの証明書の設定は省略）:

```nginx
# console.<ドメイン> と apps.<ドメイン>
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    client_max_body_size 100m;
}

# api.<ドメイン>
location /chat-widget/ {
    proxy_pass http://127.0.0.1:8081/;
    add_header Access-Control-Allow-Origin *;
}
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_buffering off;
    proxy_read_timeout 900s;
    client_max_body_size 100m;
}
```

HestiaCPでは、3つのホスト名をWebドメインとして追加してLet's Encryptの証明書を有効にし、上の内容を含むプロキシテンプレートを割り当てます。

その後、起動します。

```sh
docker compose up -d --build
```

## 4. 起動後に確認すること

- `docker compose ps` で、すべてのサービスが動いていること（`console-migrate`・`minio-init`・`batch-seed` は終了して `Exited (0)` になるのが正常です）
- `https://console.<ドメイン>` に `admin` でログインできること
- プロンプトを作って、チャット画面で応答が返ること

## トラブル対処

### ポートが使用中で起動しない

次のように `address already in use` が出る場合は、そのポートをサーバーの別のプログラムがすでに使っています。

```
failed to bind host port 127.0.0.1:8081/tcp: address already in use
```

1つのサービスが起動できないと、ほかのサービスも `Skipped` や `not started` になって止まります。最初の `Error` が原因です。

Gen2Goが使うポートを、まとめて確認します。

```sh
sudo ss -ltnp | grep -E ':(8000|8080|8081|5432|9000|9001|80|443)\b'
```

使われているポートは、`.env` で空いている番号に変えます。

| `.env` の項目 | 既定 | サービス |
|---|---|---|
| `CONSOLE_PORT` | `8000` | console-app |
| `API_PORT` | `8080` | api |
| `CHAT_WIDGET_PORT` | `8081` | chat-widget |
| `PG_PORT` | `5432` | PostgreSQL |
| `MINIO_API_PORT` / `MINIO_CONSOLE_PORT` | `9000` / `9001` | オブジェクトストレージ |
| `HTTP_PORT` / `HTTPS_PORT` | `80` / `443` | 同梱のCaddy |

- **同梱のCaddyを使う場合**：Caddyは各サービスにDockerの中で直接つなぐので、上の表の `HTTP_PORT` / `HTTPS_PORT` 以外は、番号を変えてもほかの設定は要りません。80番・443番をすでにnginxなどが使っている場合は、Caddyは使わずに「[別のリバースプロキシを使う場合](#別のリバースプロキシhestiacpなどを使う場合)」の構成にしてください。
- **別のリバースプロキシを使う場合**：転送先（`proxy_pass http://127.0.0.1:8081/;` など）の番号を、変えた番号にそろえてください。

変えたら、同じディレクトリで再実行します。

```sh
docker compose up -d --build
```

### オブジェクトストレージのイメージを取得できない

MinIOの公式イメージ（Docker Hubの `minio/minio`・`minio/mc`、quay.ioの `quay.io/minio/*`）は、配布が止まり取得できなくなりました。この構成では、MinIO互換のフォークである [Silo](https://github.com/pgsty/silo)（`pgsty/silo`）を使います。データの形式・環境変数・`mc` コマンドはMinIOと同じなので、MinIOで作ったデータボリュームをそのまま使えます。

古い `docker-compose.yml` で `pull access denied` や `401 Unauthorized` が出る場合は、このリポジトリを更新してから、同じディレクトリで次を実行してください。

```sh
docker compose pull minio minio-init
docker compose up -d --build
```

ほかのイメージに出る `Interrupted` は、いずれかの取得の失敗に伴う中断の場合があります。最初の `Error` を解消してから再実行してください。

## メール

`.env` の `SMTP_SERVER` が空のあいだは、メールを送らずに内容を console-app のログに出します。
パスワードリセット・招待・メールアドレスの確認を使う場合は、SMTPを設定してください（[configuration.md](configuration.md) の「メール」）。
SMTPを設定するまでは、`ACCOUNT_EMAIL_VERIFICATION` を `none` のままにしてください。

## 更新

```sh
cd gen2go
git pull
cd deploy/docker-compose
docker compose up -d --build
```

データベースのマイグレーションは、起動時に `console-migrate` が自動で適用します。

## バックアップ

`./backup.sh` でデータベースとファイルをバックアップできます。詳しくは [BACKUP.md](../deploy/docker-compose/BACKUP.md) を参照してください。
バックアップはサーバーの中に保存されるため、定期的にサーバーの外へコピーしてください。

## セキュリティについて

- 各サービスのポートは、既定ではサーバーの中（127.0.0.1）からだけ接続できます。Dockerが公開するポートはサーバーのファイアウォール（ufwなど）の設定を通らないことがあるため、`BIND_ADDRESS` は変えないでください。
- 外部に公開するのは、Caddy（またはリバースプロキシ）の80/443番だけです。
- `.env` には秘密鍵とパスワードが入っています。他人に見せず、gitにも入れないでください。
- `DJANGO_DEBUG` は有効にしないでください。
