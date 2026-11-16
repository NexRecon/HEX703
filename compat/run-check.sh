#!/usr/bin/env bash
# Start a throwaway OpenCTI <version> (empty, low memory, introspection on), run
# compat/check.py against it, remove it. usage: compat/run-check.sh <opencti-version>
# Docker as another command (the dev PC uses sudo): HEX_DOCKER="sudo docker".
set -euo pipefail
[ $# -eq 1 ] && [[ $1 =~ ^[0-9][0-9.]*$ ]] || { echo "usage: $0 <opencti-version>" >&2; exit 2; }
repo=$(cd "$(dirname "$0")/.." && pwd)
read -ra dk <<<"${HEX_DOCKER:-docker}"
port=18080
d=$(mktemp -d)
project="hexcompat$$"
dc() { "${dk[@]}" compose --progress quiet -p "$project" -f "$d/docker-compose.yml" -f "$d/introspection.yml" "$@"; }
trap 'dc down -v >/dev/null 2>&1; rm -rf "$d"' EXIT

cp "$repo"/deploy/{docker-compose.yml,init-secrets.sh,rabbitmq.conf} "$repo/compat/introspection.yml" "$d/"
{ cat "$repo/deploy/.env.example"; printf '%s\n' "OPENCTI_VERSION=$1" "OPENCTI_PORT=$port" \
  "OPENCTI_BASE_URL=http://localhost:$port" ELASTIC_MEMORY_SIZE=512m OPENCTI_NODE_MEMORY_MB=1536; } >"$d/.env"
"$d/init-secrets.sh" >/dev/null
grep '^APP__ADMIN__TOKEN=' "$d/secrets/opencti.env" | cut -d= -f2- >"$d/token"

echo "starting OpenCTI $1 (a few minutes)"
dc up -d --quiet-pull --wait --wait-timeout 900 opencti >/dev/null
cd "$repo"
OPENCTI_URL="http://127.0.0.1:$port" OPENCTI_TOKEN_FILE="$d/token" uv run --locked compat/check.py
