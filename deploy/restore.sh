#!/usr/bin/env bash
# Restore a backup made by backup.sh onto this stack, replacing all its data.
# usage: sudo deploy/restore.sh <backup-dir> --yes
set -euo pipefail
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
compose=(docker compose --progress quiet -f "$deploy/docker-compose.yml")
src=${1:-}
[ -n "$src" ] && [ -d "$src" ] || { echo "usage: $0 <backup-dir> --yes" >&2; exit 2; }
[ "${2:-}" = --yes ] || { echo "this replaces ALL stack data with $src; add --yes" >&2; exit 2; }
src=$(cd "$src" && pwd -P)
case $(basename "$src") in .partial-*) echo "$src is an unfinished backup; pick a complete one" >&2; exit 1 ;; esac

project=$("${compose[@]}" config --format json | jq -r .name)
mapfile -t volumes < <("${compose[@]}" config --volumes)
exec 9>"/run/lock/hex703-$project.lock"
flock -n 9 || { echo "another backup or restore of $project is running" >&2; exit 1; }

# Check everything before touching anything. A backup lists the volumes it archived (`volumes`):
# each must be here and readable, else nothing is changed (a copy may have lost a file). A
# current volume missing from that list was added to the stack after the backup: it is emptied,
# so it matches the restored data (the Telegram collector then re-reads its newest messages,
# which updates the same Reports). Backups made before the list existed: every archive must be
# here, except volumes added since then.
legacy_newer=(telegramstate) # added in #79, before backups listed their volumes
[ -d "$src/secrets" ] || { echo "missing secrets/ in $src" >&2; exit 1; }
if [ -f "$src/volumes" ]; then
  mapfile -t listed <"$src/volumes"
else
  listed=()
  for v in "${volumes[@]}"; do [[ " ${legacy_newer[*]} " == *" $v "* && ! -f "$src/$v.tgz" ]] || listed+=("$v"); done
fi
for v in "${listed[@]}"; do
  [ -f "$src/$v.tgz" ] || { echo "missing $v.tgz in $src; nothing was changed" >&2; exit 1; }
  docker run --rm -v "$src:/b:ro" busybox:1.37.0 tar tzf "/b/$v.tgz" >/dev/null 2>&1 ||
    { echo "$v.tgz in $src is unreadable or truncated; nothing was changed" >&2; exit 1; }
done
added=()
for v in "${volumes[@]}"; do
  [[ " ${listed[*]} " == *" $v "* ]] && continue
  # A truly newer volume has no archive; one with an archive means the list itself is damaged.
  [ ! -e "$src/$v.tgz" ] || { echo "$src/volumes does not list $v but $v.tgz is there: the list is damaged; nothing was changed" >&2; exit 1; }
  added+=("$v")
done
for v in "${added[@]}"; do echo "note: $v is newer than this backup; it will be emptied" >&2; done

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

"${compose[@]}" stop -t 120 >/dev/null 2>&1 || true
"${compose[@]}" create >/dev/null # makes sure every volume exists with compose's labels
for v in "${volumes[@]}"; do
  untar="tar xzf /b/$v.tgz -C /v"
  [[ " ${added[*]} " == *" $v "* ]] && untar=true # newer than the backup: left empty
  docker run --rm -v "${project}_$v:/v" -v "$src:/b:ro" busybox:1.37.0 \
    sh -c "find /v -mindepth 1 -delete && $untar"
done
"${compose[@]}" up -d >/dev/null
echo "restored $src; started the stack"
