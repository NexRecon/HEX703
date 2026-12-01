#!/usr/bin/env bash
# One-click OpenCTI update, server side (#170). The settings page's Upgrade tab can only write a
# request file in deploy/upgrade/request/ (the one folder it can write); this root job does the
# work and reports in deploy/upgrade/state/ (root-owned, read-only for the page). Root never
# writes where the page can, and moves the request out before reading it (no symlink tricks).
#   check            running, tested and newest versions -> status.json
#   upgrade X.Y.Z    only to the tested version (OPENCTI_VERSION in origin/main's
#                    deploy/.env.example: CI's compat check passed, our add-ons are pinned to it),
#                    only with backups on and every .env key the tested compose file needs (#192):
#                    pull, inventory save, backup, pull images, build, bump, up, inventory compare;
#                    a loss found by the compare is a failure
#   --from-request   take deploy/upgrade/request/request ("check" or "upgrade X.Y.Z"), run it
#   --plan ...       print what would run, run nothing (tests)
# usage: sudo deploy/upgrade.sh check | upgrade <X.Y.Z> | --from-request | --plan <args>
# It never rolls back on its own: on failure the status says which step; docs/runbook.md says how.
set -euo pipefail
shopt -s inherit_errexit
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
repo=$(dirname "$deploy")
inbox="$deploy/upgrade/request" # the settings page writes here
dir="$deploy/upgrade/state"      # root writes here; the page mounts it read-only
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"

usage() { echo "usage: sudo deploy/upgrade.sh check | upgrade <X.Y.Z> | --from-request | --plan <args>" >&2; exit 2; }
plan=0
if [ "${1:-}" = --plan ]; then plan=1; shift; fi
version_ok() { [[ $1 =~ ^[0-9]{1,4}\.[0-9]{1,8}\.[0-9]{1,8}$ ]]; }
newer() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" = "$1" ]; } # newer A B: A > B

# --- the three versions (tests set HEX_TEST_* instead of asking OpenCTI, git and Docker Hub)
owner=$(conf HEX_UID 1000)
[[ $owner =~ ^[0-9]+$ && $owner -gt 0 ]] || { echo "HEX_UID must be the deploy user's uid, not root" >&2; exit 2; }
as_owner() { if [ "$(id -u)" = "$owner" ]; then "$@"; else sudo -u "#$owner" "$@"; fi; } # git: never root
running() {
  [ -n "${HEX_TEST_RUNNING:-}" ] && { echo "$HEX_TEST_RUNNING"; return; }
  api_init >/dev/null && gql '{ about { version } }' | jq -r '.data.about.version'
}
tested() { # prints "<version> <commit>": the upgrade then pulls exactly that commit
  [ -n "${HEX_TEST_TESTED:-}" ] && { echo "$HEX_TEST_TESTED ${HEX_TEST_COMMIT:-0000000}"; return; }
  as_owner git -C "$repo" fetch -q origin main
  local sha
  sha=$(as_owner git -C "$repo" rev-parse origin/main)
  echo "$(as_owner git -C "$repo" show "$sha:deploy/.env.example" | grep -E '^OPENCTI_VERSION=' | cut -d= -f2) $sha"
}
compose_at() { # the compose file of the tested commit $1 (tests: HEX_TEST_COMPOSE)
  if [ -n "${HEX_TEST_TESTED:-}" ]; then cat "${HEX_TEST_COMPOSE:-/dev/null}"; return; fi
  as_owner git -C "$repo" show "$1:deploy/docker-compose.yml"
}
missing_keys() { # the ${KEY:?} the compose file at $1 requires that deploy/.env does not set
  local file k out=()
  file=$(compose_at "$1")
  for k in $(grep -oE '\$\{[A-Za-z0-9_]+:\?' <<<"$file" | sed -E 's/^\$\{//; s/:\?$//' | sort -u); do
    [ -n "$(conf "$k" "")" ] || out+=("$k")
  done
  echo "${out[*]}"
}
newest() {
  [ -n "${HEX_TEST_NEWEST:-}" ] && { echo "$HEX_TEST_NEWEST"; return; }
  curl -fsS 'https://hub.docker.com/v2/repositories/opencti/platform/tags?page_size=100&ordering=last_updated' |
    jq -r '.results[].name' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -1 || true
}

# --- status.json: what the Upgrade tab shows
write_status() { # write_status <jq filter> [jq args...]: merge into status.json, owned by the deploy user
  local old='{}' filter=$1
  shift
  [ -r "$dir/status.json" ] && old=$(cat "$dir/status.json")
  jq -n --argjson old "$old" --arg at "$(date -u +%FT%TZ)" "$@" "$filter" >"$dir/status.json.partial"
  chmod 644 "$dir/status.json.partial" # the page reads it through its read-only mount
  mv "$dir/status.json.partial" "$dir/status.json"
}
status() { # status <state> <step> [result]
  [ "$plan" = 1 ] && { echo "status: $1 | $2${3:+ | $3}"; return; }
  write_status '$old + {state: $s, step: $st, result: $r, updated: $at}' --arg s "$1" --arg st "$2" --arg r "${3:-}"
}

interrupted() { # a run killed mid-way (timeout, reboot) left "running": say so; we hold the lock
  [ "$plan" = 1 ] || [ ! -r "$dir/status.json" ] && return 0
  if [ "$(jq -r '.state // ""' "$dir/status.json")" = running ]; then
    status failed "interrupted during: $(jq -r '.step // "?"' "$dir/status.json")" "see deploy/upgrade/state/upgrade.log"
  fi
}

do_check() {
  local r t n
  r=$(running || true) t=$(tested || true) n=$(newest)
  t=${t%% *}
  for v in "$r" "$t"; do version_ok "$v" || { status failed "check: could not read the versions"; return 1; }; done
  version_ok "$n" || n=""
  [ "$plan" = 1 ] && { echo "running=$r tested=$t newest=$n"; return; }
  write_status '$old + {running: $r, tested: $t, newest: $n, checked: $at}
    + (if ($old.state // "") == "failed" or ($old.state // "") == "done" then {} else {state: "idle"} end)' \
    --arg r "$r" --arg t "$t" --arg n "$n"
}

step() { # step <name> <command...>: record it, run it (or print it under --plan), stop on failure
  local name=$1
  shift
  status running "$name"
  [ "$plan" = 1 ] && { echo "run: $*"; return; }
  echo "== $(date -u +%FT%TZ) $name: $*" >>"$dir/upgrade.log"
  "$@" >>"$dir/upgrade.log" 2>&1 || { status failed "$name" "see deploy/upgrade/state/upgrade.log"; exit 1; }
}

refuse() { status failed "refused: $1"; echo "refused: $1" >&2; exit 1; }

do_upgrade() {
  local want=$1 r t sha
  version_ok "$want" || usage
  r=$(running)
  read -r t sha <<<"$(tested)"
  [[ $sha =~ ^[0-9a-f]{7,40}$ ]] || refuse "could not read the tested commit"
  [ "$want" = "$t" ] || refuse "$want is not the tested version ($t)"
  newer "$want" "$r" || refuse "$want is not newer than the running $r"
  # checked before anything changes: no fresh backup, or a key the new code needs, is a refusal
  [ "$(conf BACKUP_ENABLED true)" = true ] || refuse "backups are off (BACKUP_ENABLED=false): an update needs a fresh one"
  local missing
  missing=$(missing_keys "$sha")
  [ -z "$missing" ] || refuse "deploy/.env lacks $missing, which the tested code needs: add it (deploy/.env.example), then update"
  local stamp before
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  before="$repo/backups/inventory-before-$stamp.json"
  local compose=(docker compose -f "$deploy/docker-compose.yml")
  step "get the tested code" as_owner git -C "$repo" merge -q --ff-only "$sha" # the commit checked
  step "save the inventory" "$deploy/inventory.sh" save "$before"
  step "back up" "$deploy/backup.sh"
  # pull and build for the new version first (the shell's value wins over .env); .env changes
  # only once the images exist, so a failed build leaves .env and the stack as they were
  # our own hex703/* images cannot be pulled (they are built next): a pull error is expected
  step "pull the new images" sh -c "OPENCTI_VERSION=$want ${compose[*]} pull -q || true"
  step "build our images" env OPENCTI_VERSION="$want" "${compose[@]}" build
  step "set OPENCTI_VERSION=$want" sed -i "s/^OPENCTI_VERSION=.*/OPENCTI_VERSION=$want/" "$deploy/.env"
  step "start the stack" "${compose[@]}" up -d --wait --wait-timeout 900
  status running "compare the inventory"
  local out code=0
  if [ "$plan" = 1 ]; then # tests: HEX_TEST_COMPARE is the compare's exit code
    echo "run: $deploy/inventory.sh compare $before"
    [ -n "${HEX_TEST_COMPARE:-}" ] || return 0
    out="test compare" code=$HEX_TEST_COMPARE
  else
    out=$("$deploy/inventory.sh" compare "$before" 2>&1) || code=$?
    echo "$out" >>"$dir/upgrade.log"
  fi
  case $code in
    0) status "done" "upgraded to $want" "nothing was lost" ;;
    1) status failed "compare the inventory" "upgraded to $want, but data was lost: $(tail -1 <<<"$out"); see deploy/upgrade/state/upgrade.log" ;;
    *) status failed "compare the inventory" "the check could not run; see deploy/upgrade/state/upgrade.log" ;;
  esac
  [ "$plan" = 1 ] || do_check || true
  [ "$code" = 0 ] # a loss, or no check, is a failed update (#192)
}

run() {
  case ${1:-} in
    check) [ $# -eq 1 ] || usage; do_check ;;
    upgrade) [ $# -eq 2 ] || usage; do_upgrade "$2" ;;
    *) usage ;;
  esac
}

if [ "$plan" = 0 ]; then # deploy/upgrade/ and state/ root-owned: nobody else can swap state/ for a link
  [ "$(stat -c %u "$deploy/upgrade")" = "$(id -u "${HEX_STATE_OWNER:-root}")" ] && [ ! -L "$deploy/upgrade" ] ||
    { echo "deploy/upgrade must be a root-owned folder (docs/runbook.md, One-click update)" >&2; exit 2; }
  [ ! -L "$dir" ] || { echo "deploy/upgrade/state is a link: refused" >&2; exit 2; }
  install -d -m 755 -o "${HEX_STATE_OWNER:-root}" "$dir"
fi
# one run at a time, and never during the nightly backup (its service takes the same lock)
exec 9>"${HEX_UPGRADE_LOCK:-/run/hex703-stack.lock}"
flock -w "${HEX_LOCK_WAIT:-7200}" 9 || { echo "the stack lock is busy" >&2; exit 1; }
if [ "${1:-}" = --from-request ]; then
  [ $# -eq 1 ] || usage
  [ -e "$inbox/request" ] || [ -L "$inbox/request" ] || exit 0 # the path unit fires on delete too
  # Move it out of the page's folder first: rename never follows a link, and the page cannot
  # swap what root then reads. Only a small regular file is read.
  taken="$dir/.request.$$"
  if [ "$plan" = 1 ]; then cp -P "$inbox/request" "$taken"; else mv -f -T "$inbox/request" "$taken" 2>/dev/null || exit 0; fi
  if [ -L "$taken" ] || [ ! -f "$taken" ] || [ "$(stat -c %s "$taken")" -gt 64 ]; then
    rm -rf "$taken" # a folder too
    echo "refused request: not a small regular file" >&2
    exit 2
  fi
  line=$(head -c 64 "$taken" | head -1 | tr -d '\r') # never more than 64 bytes, even if it grows
  rm -f "$taken"
  [[ $line =~ ^(check|upgrade\ [0-9.]+)$ ]] || { echo "refused request: '$line'" >&2; exit 2; }
  # shellcheck disable=SC2086 # one or two words, checked above
  set -- $line
fi
[ $# -ge 1 ] || usage
interrupted
run "$@"
