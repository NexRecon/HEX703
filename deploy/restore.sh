#!/usr/bin/env bash
# Restore a backup made by backup.sh onto this stack, replacing all its data.
# usage: sudo deploy/restore.sh <backup-dir> --yes
set -euo pipefail
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd)
compose=(docker compose --progress quiet -f "$deploy/docker-compose.yml")
src=${1:-}
[ -n "$src" ] && [ -d "$src" ] || { echo "usage: $0 <backup-dir> --yes" >&2; exit 2; }
[ "${2:-}" = --yes ] || { echo "this replaces ALL stack data with $src; add --yes" >&2; exit 2; }
src=$(cd "$src" && pwd)

project=$("${compose[@]}" config --format json | jq -r .name)
mapfile -t volumes < <("${compose[@]}" config --volumes)
for v in "${volumes[@]}"; do [ -f "$src/$v.tgz" ] || { echo "missing $v.tgz in $src" >&2; exit 1; }; done
[ -d "$src/secrets" ] || { echo "missing secrets/ in $src" >&2; exit 1; }

# The data is encrypted with the backup's APP__ENCRYPTION_KEY: its secrets must be the ones in use.
if [ -d "$deploy/secrets" ] && [ -n "$(ls -A "$deploy/secrets")" ]; then
  diff -rq "$src/secrets" "$deploy/secrets" >/dev/null || {
    echo "deploy/secrets differs from the backup's secrets; move it aside first (docs/runbook.md)" >&2
    exit 1
  }
else
  mkdir -p "$deploy/secrets" && chmod 700 "$deploy/secrets"
  cp -a "$src/secrets/." "$deploy/secrets/"
fi

"${compose[@]}" stop >/dev/null 2>&1 || true
"${compose[@]}" create >/dev/null # makes sure every volume exists with compose's labels
for v in "${volumes[@]}"; do
  docker run --rm -v "${project}_$v:/v" -v "$src:/b:ro" busybox:1.37.0 \
    sh -c "find /v -mindepth 1 -delete && tar xzf /b/$v.tgz -C /v"
done
"${compose[@]}" up -d >/dev/null
echo "restored $src; started the stack"
