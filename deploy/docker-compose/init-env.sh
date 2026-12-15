#!/bin/sh
# .env.example から .env を作り、空の秘密鍵・パスワードをランダムな値で埋める。
#
#   cd deploy/docker-compose
#   ./init-env.sh                          # このマシンだけで使う（http://console.localhost:8000）
#   ./init-env.sh gen2go.example.jp        # ドメインで公開する（同梱のCaddyでHTTPS）
#   ./init-env.sh --no-caddy gen2go.example.jp
#                                          # ドメインで公開し、HestiaCPなど別のリバースプロキシを使う
#
# 生成する項目: DJANGO_SECRET_KEY, DJANGO_SERIALIZE_KEY, MANAGEMENT_API_KEY,
#               PG_PASSWORD, MINIO_ROOT_PASSWORD, ADMIN_PASSWORD
# 既存の .env は上書きしない（PostgreSQL・MinIOのパスワードは初回起動後に変えても反映されないため）。
# 必要なもの: openssl
set -eu

usage() {
    echo "usage: $0 [--no-caddy] [domain]" >&2
    exit 2
}

use_caddy=1
domain=
while [ $# -gt 0 ]; do
    case "$1" in
        --no-caddy) use_caddy=0 ;;
        -h|--help) usage ;;
        -*) usage ;;
        *) [ -z "$domain" ] || usage; domain=$1 ;;
    esac
    shift
done
if [ -n "$domain" ] && ! printf '%s' "$domain" | grep -Eq '^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$'; then
    echo "invalid domain: $domain" >&2
    exit 2
fi
profiles=
if [ -n "$domain" ] && [ $use_caddy -eq 1 ]; then
    profiles=caddy
fi

cd "$(dirname "$0")"

if [ -e .env ]; then
    echo ".env already exists. Remove it first if you really want to regenerate it." >&2
    exit 1
fi
if ! command -v openssl >/dev/null 2>&1; then
    echo "openssl is required." >&2
    exit 1
fi

# URLセーフなランダム文字列（base64urlの記号 - _ を含む。パディングなし）
rand() {
    openssl rand -base64 "$1" | tr -d '\n=' | tr '+/' '-_'
}

# Fernetの鍵: 32バイトをbase64url（パディングあり）
fernet_key() {
    openssl rand -base64 32 | tr -d '\n' | tr '+/' '-_'
}

# パスワードは英数字だけにする（URLやシェルに渡しても困らないように）
password() {
    openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-24
}

secret_key=$(rand 48)
serialize_key=$(fernet_key)
management_api_key=$(rand 32)
pg_password=$(password)
minio_password=$(password)
admin_password=$(password)

umask 077
sed \
    -e "s|^DJANGO_SECRET_KEY=\$|DJANGO_SECRET_KEY=${secret_key}|" \
    -e "s|^DJANGO_SERIALIZE_KEY=\$|DJANGO_SERIALIZE_KEY=${serialize_key}|" \
    -e "s|^MANAGEMENT_API_KEY=\$|MANAGEMENT_API_KEY=${management_api_key}|" \
    -e "s|^PG_PASSWORD=\$|PG_PASSWORD=${pg_password}|" \
    -e "s|^MINIO_ROOT_PASSWORD=\$|MINIO_ROOT_PASSWORD=${minio_password}|" \
    -e "s|^ADMIN_PASSWORD=\$|ADMIN_PASSWORD=${admin_password}|" \
    -e "s|^GEN2GO_DOMAIN=\$|GEN2GO_DOMAIN=${domain}|" \
    -e "s|^COMPOSE_PROFILES=\$|COMPOSE_PROFILES=${profiles}|" \
    .env.example > .env

echo "Created .env (permissions 600)."
echo
echo "  admin password: ${admin_password}"
echo
echo "Next:"
echo "  1. Set the LLM API keys you use (OPENAI_API_KEY etc.) in .env"
if [ -z "$domain" ]; then
    echo "  2. docker compose up -d --build"
    echo "  3. Open http://console.localhost:8000 and log in as 'admin'"
else
    echo "  2. Point console.${domain}, apps.${domain} and api.${domain} to this server in DNS"
    if [ $use_caddy -eq 1 ]; then
        echo "     (ports 80 and 443 must be reachable from the internet)"
    else
        echo "     and configure your reverse proxy (see docs/deployment.md)"
    fi
    echo "  3. docker compose up -d --build"
    echo "  4. Open https://console.${domain} and log in as 'admin'"
fi
