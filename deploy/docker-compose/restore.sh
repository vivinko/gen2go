#!/usr/bin/env bash
# backup.sh で取得したバックアップから、Gen2Go（Docker Compose版）を復元する。
#
#   ./restore.sh <gen2go-backup-YYYYmmdd-HHMMSS.tar.gz> [--yes]
#
# 現在のデータは上書きされる（DBはバックアップの内容に置き換わり、MinIOのバケットは
# バックアップと同じ内容になる。バックアップにないファイルは削除される）。
# 実行前に確認を求める（--yes で省略）。
#
# 手順: アプリのコンテナを止める → postgres/minio を起動 → 2つのDBを pg_restore →
#       MinIOの各バケットを mc mirror で戻す → 全サービスを起動する。
# 詳細は BACKUP.md を参照。
set -euo pipefail
trap 'echo "ERROR: restore failed at line $LINENO" >&2' ERR

cd "$(dirname "$0")"

archive="${1:-}"
assume_yes="${2:-}"
if [ -z "$archive" ] || [ ! -f "$archive" ]; then
    echo "usage: ./restore.sh <gen2go-backup-YYYYmmdd-HHMMSS.tar.gz> [--yes]" >&2
    exit 1
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
tar -C "$work" -xzf "$archive"
for f in gen2go.dump gen2go_ks.dump; do
    if [ ! -f "$work/$f" ]; then
        echo "ERROR: $archive に $f がありません" >&2
        exit 1
    fi
done
mkdir -p "$work/minio"

project="$(docker compose config --format json 2>/dev/null | sed -n 's/^ *"name": *"\([^"]*\)".*/\1/p' | head -n 1)"
echo "復元元   : $archive"
[ -f "$work/manifest.txt" ] && sed 's/^/           /' "$work/manifest.txt"
echo "復元先   : Composeプロジェクト「${project}」"
echo "現在のDB（gen2go / gen2go_ks）とMinIOのバケットの内容は、バックアップの内容で上書きされます。"
if [ "$assume_yes" != "--yes" ]; then
    read -r -p "続けますか？ yes と入力してください: " answer
    if [ "$answer" != "yes" ]; then
        echo "中止しました。"
        exit 1
    fi
fi

echo "[$(date '+%F %T')] restore start"
echo "  アプリのコンテナを停止"
docker compose stop console-app api worker indexer batch-dispatcher chat-widget >/dev/null 2>&1 || true
echo "  postgres / minio を起動"
docker compose up -d --wait postgres minio >/dev/null

echo "  pg_restore gen2go"
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < "$work/gen2go.dump"
echo "  pg_restore gen2go_ks"
docker compose exec -T postgres sh -c '
    psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT 1 FROM pg_database WHERE datname = '\''gen2go_ks'\''" | grep -q 1 \
        || createdb -U "$POSTGRES_USER" gen2go_ks
'
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d gen2go_ks --clean --if-exists --no-owner' < "$work/gen2go_ks.dump"

echo "  mc mirror (buckets)"
docker compose run --rm --no-deps -T \
    --user "$(id -u):$(id -g)" \
    -v "$(cd "$work/minio" && pwd):/backup:ro" \
    --entrypoint sh minio-init -c '
        set -e
        mc --config-dir /tmp/.mc alias set local http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null
        for dir in /backup/*/; do
            [ -d "$dir" ] || continue
            bucket="${dir%/}"
            bucket="${bucket##*/}"
            mc --config-dir /tmp/.mc mb --ignore-existing "local/$bucket" >/dev/null
            mc --config-dir /tmp/.mc mirror --quiet --overwrite --remove "$dir" "local/$bucket" >/dev/null
            echo "    bucket: $bucket"
        done
    '

echo "  全サービスを起動"
docker compose up -d >/dev/null
echo "[$(date '+%F %T')] restore done"
