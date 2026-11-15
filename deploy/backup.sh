#!/usr/bin/env bash
# Cold backup of the stack (docs/runbook.md, Backup): stop, archive every compose volume
# plus .env and secrets/, restart what was running. Settings in .env: BACKUP_ENABLED,
# BACKUP_DIR (relative to deploy/), BACKUP_KEEP. Run as root (sudo / systemd).
# shortcut: cold backup = ~1 min downtime; switch to Elasticsearch snapshots if that ever matters.
set -euo pipefail
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
compose=(docker compose --progress quiet -f "$deploy/docker-compose.yml")

# Read KEY from .env the way compose does: last one wins; inline " # comment", surrounding
# whitespace and one pair of quotes are dropped.
conf() {
  local v
  v=$(grep -E "^[[:space:]]*$1=" "$deploy/.env" | tail -1 | cut -d= -f2-) || true
  v=${v%%[[:space:]]#*}
  v=$(sed -E "s/^[[:space:]]+|[[:space:]]+\$//g; s/^\"(.*)\"\$/\\1/; s/^'(.*)'\$/\\1/" <<<"$v")
  echo "${v:-$2}"
}

enabled=$(conf BACKUP_ENABLED true)
case $enabled in
  true) ;;
  false) echo "backup disabled (BACKUP_ENABLED=false)"; exit 0 ;;
  *) echo "BACKUP_ENABLED must be true or false, got '$enabled'" >&2; exit 1 ;;
esac
keep=$(conf BACKUP_KEEP 7)
[[ $keep =~ ^[1-9][0-9]*$ ]] || { echo "BACKUP_KEEP must be a positive integer, got '$keep'" >&2; exit 1; }
dir=$(conf BACKUP_DIR ../backups)
[[ $dir = /* ]] || dir="$deploy/$dir"
dir=$(realpath -m "$dir")
case $dir in
  / | "$deploy" | "$(dirname "$deploy")")
    echo "BACKUP_DIR must be its own folder, not '$dir' (it gets chmod 700)" >&2; exit 1 ;;
esac

project=$("${compose[@]}" config --format json | jq -r .name)
mapfile -t volumes < <("${compose[@]}" config --volumes)
umask 077
mkdir -p "$dir"
chmod 700 "$dir"

# One backup or restore at a time per project (timer, boot catch-up and manual runs).
exec 9>"/run/lock/hex703-$project.lock"
flock -n 9 || { echo "another backup or restore of $project is running" >&2; exit 1; }

ts=$(date -u +%Y%m%dT%H%M%SZ)
partial="$dir/.partial-$ts"
mkdir "$partial"

mapfile -t running < <("${compose[@]}" ps --services --status running | grep .)
restart() { [ ${#running[@]} -eq 0 ] || "${compose[@]}" start "${running[@]}" >/dev/null; }
trap restart EXIT
"${compose[@]}" stop -t 120 >/dev/null # give Elasticsearch time to flush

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
