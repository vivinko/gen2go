#!/usr/bin/env bash
# Gen2Go（Docker Compose版）のバックアップを取得する。
#
#   ./backup.sh [保存先ディレクトリ]
#
# 次の3つを1つのファイル <保存先>/gen2go-backup-<日時>.tar.gz にまとめる:
#   - gen2go.dump    : 本体用DB（ユーザー・プロンプト・ナレッジストア定義・会話履歴・生成ログ等）
#   - gen2go_ks.dump : ベクトルストア用DB（ナレッジのベクトルデータ）
#   - minio/         : MinIOの全バケット（ナレッジのファイル・生成画像）
#
# 設定（環境変数、または .env に書く）:
#   BACKUP_DIR             保存先（既定 ./backups。引数で指定した場合はそちらを優先）
#   BACKUP_RETENTION_DAYS  これより古いバックアップを削除する日数（既定 7。0で削除しない）
#
# postgres と minio のコンテナが起動している必要がある。アプリを止める必要はない
# （pg_dumpは一貫したスナップショットを取る。MinIOはファイル単位でコピーする）。
# 定期実行の例（毎日3時、crontab -e）:
#   0 3 * * * cd /path/to/gen2go-oss/deploy/docker-compose && ./backup.sh >> backups/backup.log 2>&1
#
# 復元は ./restore.sh を使う。詳細は BACKUP.md を参照。
set -euo pipefail
trap 'echo "ERROR: backup failed at line $LINENO" >&2' ERR

cd "$(dirname "$0")"

# .env から1つの値だけ読む（.envをシェルとして読み込むと、パスワード等の記号で壊れるため）
read_env() {
    local key="$1"
    [ -f .env ] || return 0
    { grep -E "^${key}=" .env || true; } | tail -n 1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}

BACKUP_DIR="${1:-${BACKUP_DIR:-$(read_env BACKUP_DIR)}}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-$(read_env BACKUP_RETENTION_DAYS)}"
RETENTION_DAYS="${RETENTION_DAYS:-7}"

if ! docker compose ps --status running --services 2>/dev/null | grep -qx postgres; then
    echo "ERROR: postgres コンテナが起動していません（docker compose up -d postgres minio）" >&2
    exit 1
fi
if ! docker compose ps --status running --services 2>/dev/null | grep -qx minio; then
    echo "ERROR: minio コンテナが起動していません（docker compose up -d postgres minio）" >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR"
ts="$(date +%Y%m%d-%H%M%S)"
archive="$BACKUP_DIR/gen2go-backup-$ts.tar.gz"
work="$(mktemp -d "$BACKUP_DIR/.work-$ts-XXXXXX")"
trap 'rm -rf "$work"' EXIT

echo "[$(date '+%F %T')] backup start -> $archive"

echo "  pg_dump gen2go"
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$work/gen2go.dump"
echo "  pg_dump gen2go_ks"
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -Fc gen2go_ks' > "$work/gen2go_ks.dump"

echo "  mc mirror (all buckets)"
mkdir -p "$work/minio"
docker compose run --rm --no-deps -T \
    --user "$(id -u):$(id -g)" \
    -v "$(cd "$work/minio" && pwd):/backup" \
    --entrypoint sh minio-init -c '
        set -e
        mc --config-dir /tmp/.mc alias set local http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null
        # mcのイメージにはsed/awkがないため、シェルだけで「末尾が/の語＝バケット名」を取り出す
        listing="$(mc --config-dir /tmp/.mc ls local/)"
        count=0
        for word in $listing; do
            case "$word" in
                */)
                    bucket="${word%/}"
                    mkdir -p "/backup/$bucket"
                    mc --config-dir /tmp/.mc mirror --quiet --overwrite "local/$bucket" "/backup/$bucket" >/dev/null
                    echo "    bucket: $bucket"
                    count=$((count + 1))
                    ;;
            esac
        done
        echo "    buckets: $count"
    '

{
    echo "created_at=$(date -Iseconds)"
    echo "compose_project=$(docker compose config --format json 2>/dev/null | sed -n 's/^ *"name": *"\([^"]*\)".*/\1/p' | head -n 1)"
    echo "files=gen2go.dump gen2go_ks.dump minio/"
} > "$work/manifest.txt"

tar -C "$work" -czf "$archive.tmp" .
mv "$archive.tmp" "$archive"
echo "  saved: $archive ($(du -h "$archive" | cut -f1))"

if [ "$RETENTION_DAYS" -gt 0 ] 2>/dev/null; then
    find "$BACKUP_DIR" -maxdepth 1 -name 'gen2go-backup-*.tar.gz' -mtime +"$((RETENTION_DAYS - 1))" -print -delete \
        | sed 's/^/  deleted (older than '"$RETENTION_DAYS"' days): /'
fi
echo "[$(date '+%F %T')] backup done"
