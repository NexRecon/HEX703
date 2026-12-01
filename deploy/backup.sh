#!/usr/bin/env bash
# Cold backup of the stack (docs/runbook.md, Backup): stop, archive every compose volume (of
# every profile, #191) plus .env, secrets/ and alerts/, restart what was running. Any failure
# exits non-zero, also when the restart fails. Settings in .env: BACKUP_ENABLED,
# BACKUP_DIR (relative to deploy/), BACKUP_KEEP. Run as root (sudo / systemd).
# shortcut: cold backup = ~1 min downtime; switch to Elasticsearch snapshots if that ever matters.
set -euo pipefail
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
compose=(docker compose --progress quiet -f "$deploy/docker-compose.yml")
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"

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

take_stack_lock
project=$("${compose[@]}" config --format json | jq -r .name)
[ -n "$project" ] && [ "$project" != null ] || { echo "no compose project name" >&2; exit 1; }
all=$(all_volumes)
mapfile -t volumes <<<"$all"
umask 077
mkdir -p "$dir"
chmod 700 "$dir"

# One backup or restore at a time per project (timer, boot catch-up and manual runs).
exec 9>"/run/lock/hex703-$project.lock"
flock -n 9 || { echo "another backup or restore of $project is running" >&2; exit 1; }

# A failed ps must stop here: an empty list would leave the stack down after the backup.
up=$("${compose[@]}" ps --services --status running)
mapfile -t running < <(grep . <<<"$up" || true)

started=$SECONDS
ts=$(date -u +%Y%m%dT%H%M%SZ)
partial="$dir/.partial-$ts"
mkdir "$partial"
restart() {
  [ ${#running[@]} -eq 0 ] || "${compose[@]}" start "${running[@]}" >/dev/null ||
    { echo "restart failed: the stack is down" >&2; exit 1; } # in the EXIT trap: the exit code
}
trap restart EXIT
"${compose[@]}" stop -t 120 >/dev/null # give Elasticsearch time to flush

saved=()
for v in "${volumes[@]}"; do
  # a profile never started has no volume yet: nothing to keep (docker run would create one)
  docker volume inspect "${project}_$v" >/dev/null 2>&1 || { echo "note: no volume $v yet; skipped" >&2; continue; }
  # chmod inside the container: the archive is owned by the container's root, not the caller
  docker run --rm -v "${project}_$v:/v:ro" -v "$partial:/b" busybox:1.37.0 \
    sh -c "tar czf /b/$v.tgz -C /v . && chmod 600 /b/$v.tgz"
  saved+=("$v")
done
[ ${#saved[@]} -gt 0 ] || { echo "no volume exists yet; nothing backed up" >&2; exit 1; }
printf '%s\n' "${saved[@]}" >"$partial/volumes" # restore checks every one of these is here
cp "$deploy/.env" "$partial/env"
cp -a "$deploy/secrets" "$partial/secrets" # -a: owners stay, the services read them as HEX_UID
[ ! -d "$deploy/alerts" ] || cp -a "$deploy/alerts" "$partial/alerts" # who gets alerts (#191)
mv "$partial" "$dir/$ts"
echo "backup written: $dir/$ts"

# Keep the newest $keep complete backups; leftovers of failed runs go too.
find "$dir" -mindepth 1 -maxdepth 1 -type d -name '.partial-*' -exec rm -rf {} +
mapfile -t old < <(find "$dir" -mindepth 1 -maxdepth 1 -type d -name '20*Z' | sort | head -n -"$keep")
failed=0
for o in "${old[@]}"; do rm -rf "$o" && echo "removed old backup: $o" || failed=1; done

trap - EXIT
restart # before the report: nothing after this keeps the stack down

# For the Health page (#250): when, how big, how long. Never the reason a good backup fails.
told() {
  local report
  report=$(jq -nc --arg at "$ts" --arg bytes "$(du -sb "$dir/$ts" | cut -f1)" --argjson seconds "$((SECONDS - started))" \
    --argjson kept "$(find "$dir" -mindepth 1 -maxdepth 1 -type d -name '20*Z' | wc -l)" \
    '{at: ($at | strptime("%Y%m%dT%H%M%SZ") | mktime), bytes: ($bytes | tonumber), seconds: $seconds, kept: $kept}') || return 1
  timeout -k 5 60 docker run --rm -i -v "${project}_monitorstate:/v" busybox:1.37.0 \
    sh -c 'cat >/v/backup.json.new && chmod 644 /v/backup.json.new && mv /v/backup.json.new /v/backup.json' <<<"$report"
}
if timeout -k 5 60 docker volume inspect "${project}_monitorstate" >/dev/null 2>&1; then
  told || echo "note: the Health page was not told of this backup" >&2
fi
[ "$failed" = 0 ] || { echo "an old backup could not be removed" >&2; exit 1; }
