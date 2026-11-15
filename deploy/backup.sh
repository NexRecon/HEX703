#!/usr/bin/env bash
# Cold backup of the stack (docs/runbook.md, Backup): stop, archive every compose volume
# plus .env and secrets/, restart what was running. Settings in .env: BACKUP_ENABLED,
# BACKUP_DIR (relative to deploy/), BACKUP_KEEP. Run as root (sudo / systemd).
# shortcut: cold backup = ~1 min downtime; switch to Elasticsearch snapshots if that ever matters.
set -euo pipefail
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd)
compose=(docker compose --progress quiet -f "$deploy/docker-compose.yml")
conf() { local v; v=$(grep -E "^$1=" "$deploy/.env" | tail -1 | cut -d= -f2-) || true; echo "${v:-$2}"; }

if [ "$(conf BACKUP_ENABLED true)" != true ]; then echo "backup disabled (BACKUP_ENABLED)"; exit 0; fi
dir=$(conf BACKUP_DIR ../backups); [[ $dir = /* ]] || dir="$deploy/$dir"
keep=$(conf BACKUP_KEEP 7)
[[ $keep =~ ^[1-9][0-9]*$ ]] || { echo "BACKUP_KEEP must be a positive integer" >&2; exit 1; }

project=$("${compose[@]}" config --format json | jq -r .name)
mapfile -t volumes < <("${compose[@]}" config --volumes)
ts=$(date -u +%Y%m%dT%H%M%SZ)
umask 077
mkdir -p "$dir"
chmod 700 "$dir"
partial="$dir/.partial-$ts"
mkdir "$partial"

mapfile -t running < <("${compose[@]}" ps --services --status running | grep .)
restart() { [ ${#running[@]} -eq 0 ] || "${compose[@]}" start "${running[@]}" >/dev/null; }
trap restart EXIT
"${compose[@]}" stop >/dev/null

for v in "${volumes[@]}"; do
  # chmod inside the container: the archive is owned by the container's root, not the caller
  docker run --rm -v "${project}_$v:/v:ro" -v "$partial:/b" busybox:1.37.0 \
    sh -c "tar czf /b/$v.tgz -C /v . && chmod 600 /b/$v.tgz"
done
cp "$deploy/.env" "$partial/env"
cp -r "$deploy/secrets" "$partial/secrets"
mv "$partial" "$dir/$ts"
echo "backup written: $dir/$ts"

# Keep the newest $keep complete backups; leftovers of failed runs go too.
find "$dir" -mindepth 1 -maxdepth 1 -type d -name '.partial-*' -exec rm -rf {} +
mapfile -t old < <(find "$dir" -mindepth 1 -maxdepth 1 -type d -name '20*Z' | sort | head -n -"$keep")
for o in "${old[@]}"; do rm -rf "$o" && echo "removed old backup: $o"; done
