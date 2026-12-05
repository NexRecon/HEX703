#!/usr/bin/env bash
# Restore a backup made by backup.sh onto this stack, replacing all its data (volumes of every
# profile, secrets/ when empty here, alerts/). Any failure exits non-zero (#191).
# usage: sudo deploy/restore.sh <backup-dir> --yes
set -euo pipefail
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
compose=(docker compose --progress quiet -f "$deploy/docker-compose.yml")
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"
src=${1:-}
[ -n "$src" ] && [ -d "$src" ] || { echo "usage: $0 <backup-dir> --yes" >&2; exit 2; }
[ "${2:-}" = --yes ] || { echo "this replaces ALL stack data with $src; add --yes" >&2; exit 2; }
src=$(cd "$src" && pwd -P)
case $(basename "$src") in .partial-*) echo "$src is an unfinished backup; pick a complete one" >&2; exit 1 ;; esac

take_stack_lock
[ -d "$src/secrets" ] || { echo "missing secrets/ in $src" >&2; exit 1; }
# A new machine has no secrets yet, and compose reads nothing without them (#263): the backup's are
# copied in first, and those files taken out again when the restore is refused before any change.
copied=0
unchanged() {
  local f
  [ "$copied" = 1 ] || return 0
  for f in "$src"/secrets/* "$src"/secrets/.[!.]*; do rm -f "$deploy/secrets/$(basename "$f")"; done
}
trap unchanged EXIT
mkdir -p "$deploy/secrets"
have=$(ls -A "$deploy/secrets") # a folder that cannot be read stops here: it may not be empty
if [ -z "$have" ]; then
  copied=1
  cp -a "$src/secrets/." "$deploy/secrets/"
  chmod 700 "$deploy/secrets" # after the copy: cp -a also sets the folder's mode
fi
project=$("${compose[@]}" config --format json | jq -r .name)
[ -n "$project" ] && [ "$project" != null ] || { echo "no compose project name" >&2; exit 1; }
all=$(all_volumes)
mapfile -t volumes <<<"$all"
exec 9>"/run/lock/hex703-$project.lock"
flock -n 9 || { echo "another backup or restore of $project is running" >&2; exit 1; }

# Check everything before touching anything. A backup lists the volumes it archived (`volumes`):
# each must be here and readable, else nothing is changed (a copy may have lost a file). A
# current volume missing from that list was added to the stack after the backup: it is emptied,
# so it matches the restored data (the Telegram collector then re-reads its newest messages,
# which updates the same Reports). Backups made before the list existed: every archive must be
# here, except volumes added since then.
legacy_newer=(telegramstate) # added in #79, before backups listed their volumes
# The data belongs to the OpenCTI release that wrote it: run that one (D12; docs/runbook.md).
was=$(conf OPENCTI_VERSION "" "$src/env") now=$(conf OPENCTI_VERSION "")
[ "$was" = "$now" ] || {
  echo "the backup is from OpenCTI '$was', this stack runs '$now': set OPENCTI_VERSION=$was in deploy/.env, build the images, then restore again; nothing was changed" >&2
  exit 1
}
active=$("${compose[@]}" config --volumes) # the volumes of the profiles that run here
mapfile -t active_list <<<"$active"
if [ -f "$src/volumes" ]; then
  mapfile -t listed <"$src/volumes"
else # those backups held the active profiles' volumes only
  listed=()
  for v in "${active_list[@]}"; do [[ " ${legacy_newer[*]} " == *" $v "* && ! -f "$src/$v.tgz" ]] || listed+=("$v"); done
fi
for v in "${listed[@]}"; do
  [ -f "$src/$v.tgz" ] || { echo "missing $v.tgz in $src; nothing was changed" >&2; exit 1; }
  docker run --rm -v "$src:/b:ro" busybox:1.37.0@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec tar tzf "/b/$v.tgz" >/dev/null 2>&1 ||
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
diff -rq "$src/secrets" "$deploy/secrets" >/dev/null || {
  echo "deploy/secrets differs from the backup's secrets; move it aside first (docs/runbook.md)" >&2
  exit 1
}

"${compose[@]}" stop -t 120 >/dev/null || { echo "could not stop the stack; no volume was changed" >&2; exit 1; }
copied=0 # from here on they belong to the restored stack
"${compose[@]}" create >/dev/null # makes sure every active volume exists with compose's labels
for v in "${volumes[@]}"; do
  if [[ " ${added[*]} " == *" $v "* ]]; then # not in the backup
    # a profile not active here keeps its volume as it is: the backup knows nothing of it
    [[ " ${active_list[*]} " == *" $v "* ]] || continue
    docker volume inspect "${project}_$v" >/dev/null 2>&1 || continue # newer: emptied if it exists
    untar=true
  else
    untar="tar xzf /b/$v.tgz -C /v"
    # a volume of a profile not active here: created as compose would, so compose adopts it later
    docker volume inspect "${project}_$v" >/dev/null 2>&1 ||
      docker volume create --label "com.docker.compose.project=$project" \
        --label "com.docker.compose.volume=$v" "${project}_$v" >/dev/null
  fi
  docker run --rm -v "${project}_$v:/v" -v "$src:/b:ro" busybox:1.37.0@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec \
    sh -c "find /v -mindepth 1 -delete && $untar"
done
# LeakRadar spending restarts off: the restored ledger may predate points spent since, so the
# daily cap could be passed (#218). An admin sets the cap again in Settings > Leaked logins.
if [[ " ${volumes[*]} " == *" settingsstate "* ]] && docker volume inspect "${project}_settingsstate" >/dev/null 2>&1; then
  docker run --rm -v "${project}_settingsstate:/v" busybox:1.37.0@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec sh -c '
    f=/v/leakradar-spend.json
    [ -e "$f" ] || exit 0 # no file: the cap is 0 already
    printf "{\"daily_cap\": 0}" >"$f.new" && chown "$(stat -c %u:%g "$f")" "$f.new" && chmod 600 "$f.new" && mv "$f.new" "$f"'
  echo "LeakRadar daily cap set to 0 (spending off); set it again in Settings > Leaked logins" >&2
fi
if [ -d "$src/alerts" ]; then # who gets alerts (#191); a changed file is kept beside it
  mkdir -p "$deploy/alerts"
  for f in "$src/alerts"/* "$src/alerts"/.[!.]*; do
    [ -f "$f" ] || continue # files only: the folder holds alert-channels.env
    to="$deploy/alerts/$(basename "$f")"
    [ ! -e "$to" ] || cmp -s "$f" "$to" || cp -a "$to" "$to.before-restore"
    cp -a "$f" "$to"
  done
fi
"${compose[@]}" up -d >/dev/null
echo "restored $src; started the stack"
