# バックアップと復元（Docker Compose版）

`backup.sh` と `restore.sh` で、Gen2Goのデータをまとめてバックアップ・復元できます。

## バックアップの対象

1つのファイル `gen2go-backup-<日時>.tar.gz` に、次の3つが入ります。

| ファイル | 中身 |
|---|---|
| `gen2go.dump` | 本体用DB（ユーザー、グループ、プロンプト、ナレッジストアの定義、AIモデル、会話履歴、生成ログ、ジョブ等）。`pg_dump`のカスタム形式 |
| `gen2go_ks.dump` | ベクトルストア用DB（ナレッジのベクトルデータ）。インデックスを作り直せば再生成できるが、Embeddingの費用と時間がかかるため含めている |
| `minio/<バケット名>/...` | MinIOの全バケットのファイル（アップロードしたナレッジのファイル、生成した画像） |
| `manifest.txt` | 取得日時とComposeのプロジェクト名 |

`.env`（APIキー、`DJANGO_SECRET_KEY`、`DJANGO_SERIALIZE_KEY`など）は含まれません。**`.env`は別に安全な場所へ保管してください。** 特に`DJANGO_SECRET_KEY`を失うと、復元後に全員がログアウトし、チャットの過去の会話とユーザーの紐付けが外れます。

## バックアップを取る

```bash
cd deploy/docker-compose
./backup.sh                 # ./backups/ に保存
./backup.sh /path/to/dir    # 保存先を指定
```

- `postgres`と`minio`のコンテナが起動している必要があります。アプリを止める必要はありません。
- 古いバックアップは、既定で7日を過ぎると削除されます。

設定（環境変数、または`.env`に書く）:

| 変数 | 既定値 | 内容 |
|---|---|---|
| `BACKUP_DIR` | `./backups` | 保存先（引数で指定した場合はそちらを優先） |
| `BACKUP_RETENTION_DAYS` | `7` | これより古いバックアップを削除する日数。`0`で削除しない |

### 定期実行（cron）

```cron
# 毎日3時に取得
0 3 * * * cd /path/to/gen2go-oss/deploy/docker-compose && ./backup.sh >> backups/backup.log 2>&1
```

バックアップファイルを別のサーバーやオブジェクトストレージへ送る処理は含んでいません。必要に応じて、保存先のディレクトリを別の仕組み（rsync、rclone等）で転送してください。

## 復元する

```bash
cd deploy/docker-compose
./restore.sh backups/gen2go-backup-20261115-030000.tar.gz
```

- **現在のデータは上書きされます。** DBはバックアップの内容に置き換わり、MinIOの各バケットはバックアップと同じ内容になります（バックアップにないファイルは削除されます）。
- 実行前に確認を求めます（`yes`と入力）。`--yes`を付けると確認を省略します。
- 手順: アプリのコンテナを停止 → `postgres`/`minio`を起動 → 2つのDBを`pg_restore` → MinIOのバケットを戻す → 全サービスを起動。
- 別のサーバーへ移す場合は、先にそのサーバーで`.env`（元と同じ`DJANGO_SECRET_KEY`・`DJANGO_SERIALIZE_KEY`）を用意し、`docker compose up -d --build`で一度起動してから復元してください。

## 注意

- バックアップと復元は、同じバージョンのGen2Go（同じマイグレーションまで適用済み）で行うことを想定しています。新しいバージョンへ復元した場合は、起動時のマイグレーション（console-migrate）で新しいバージョンのスキーマに更新されます。
- スクリプトは、このディレクトリの`docker-compose.yml`のプロジェクト（既定`gen2go`、環境変数`COMPOSE_PROJECT_NAME`で変更可）を対象にします。
