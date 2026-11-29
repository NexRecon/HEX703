#!/usr/bin/env bash
# One-click OpenCTI update, server side (#170). The settings page's Upgrade tab can only write a
# request (deploy/upgrade/request); this root job does the work and reports in status.json.
#   check            running, tested and newest versions -> status.json
#   upgrade X.Y.Z    only to the tested version (OPENCTI_VERSION in origin/main's
#                    deploy/.env.example: CI's compat check passed, our add-ons are pinned to it):
#                    pull, inventory save, backup, bump, pull images, build, up, inventory compare
#   --from-request   read deploy/upgrade/request ("check" or "upgrade X.Y.Z"), delete it, run it
#   --plan ...       print what would run, run nothing (tests)
# usage: sudo deploy/upgrade.sh check | upgrade <X.Y.Z> | --from-request | --plan <args>
# It never rolls back on its own: on failure the status says which step; docs/runbook.md says how.
set -euo pipefail
shopt -s inherit_errexit
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
repo=$(dirname "$deploy")
dir="$deploy/upgrade"
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"

usage() { echo "usage: sudo deploy/upgrade.sh check | upgrade <X.Y.Z> | --from-request | --plan <args>" >&2; exit 2; }
plan=0
if [ "${1:-}" = --plan ]; then plan=1; shift; fi
version_ok() { [[ $1 =~ ^[0-9]{1,4}\.[0-9]{1,8}\.[0-9]{1,8}$ ]]; }
newer() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" = "$1" ]; } # newer A B: A > B

# --- the three versions (tests set HEX_TEST_* instead of asking OpenCTI, git and Docker Hub)
as_owner() { sudo -u "#$(conf HEX_UID 1000)" "$@"; } # git runs as the deploy user, never root
running() {
  [ -n "${HEX_TEST_RUNNING:-}" ] && { echo "$HEX_TEST_RUNNING"; return; }
  api_init >/dev/null && gql '{ about { version } }' | jq -r '.data.about.version'
}
tested() {
  [ -n "${HEX_TEST_TESTED:-}" ] && { echo "$HEX_TEST_TESTED"; return; }
  as_owner git -C "$repo" fetch -q origin main
  as_owner git -C "$repo" show origin/main:deploy/.env.example | grep -E '^OPENCTI_VERSION=' | cut -d= -f2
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
  mv "$dir/status.json.partial" "$dir/status.json"
  chown "$(conf HEX_UID 1000)" "$dir/status.json"
}
status() { # status <state> <step> [result]
  [ "$plan" = 1 ] && { echo "status: $1 | $2${3:+ | $3}"; return; }
  write_status '$old + {state: $s, step: $st, result: $r, updated: $at}' --arg s "$1" --arg st "$2" --arg r "${3:-}"
}

do_check() {
  local r t n
  r=$(running || true) t=$(tested || true) n=$(newest)
  for v in "$r" "$t"; do version_ok "$v" || { status failed "check: could not read the versions"; return 1; }; done
  version_ok "$n" || n=""
  [ "$plan" = 1 ] && { echo "running=$r tested=$t newest=$n"; return; }
  write_status '$old + {running: $r, tested: $t, newest: $n, checked: $at}
    + (if ($old.state // "") == "running" then {} else {state: "idle"} end)' \
    --arg r "$r" --arg t "$t" --arg n "$n"
}

step() { # step <name> <command...>: record it, run it (or print it under --plan), stop on failure
  local name=$1
  shift
  status running "$name"
  [ "$plan" = 1 ] && { echo "run: $*"; return; }
  echo "== $(date -u +%FT%TZ) $name: $*" >>"$dir/upgrade.log"
  "$@" >>"$dir/upgrade.log" 2>&1 || { status failed "$name" "see deploy/upgrade/upgrade.log"; exit 1; }
}

refuse() { status failed "refused: $1"; echo "refused: $1" >&2; exit 1; }

do_upgrade() {
  local want=$1 r t
  version_ok "$want" || usage
  r=$(running) t=$(tested)
  [ "$want" = "$t" ] || refuse "$want is not the tested version ($t)"
  newer "$want" "$r" || refuse "$want is not newer than the running $r"
  local stamp before
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  before="$repo/backups/inventory-before-$stamp.json"
  local compose=(docker compose -f "$deploy/docker-compose.yml")
  step "get the tested code" as_owner git -C "$repo" pull -q --ff-only origin main
  step "save the inventory" "$deploy/inventory.sh" save "$before"
  step "back up" "$deploy/backup.sh"
  step "set OPENCTI_VERSION=$want" sed -i "s/^OPENCTI_VERSION=.*/OPENCTI_VERSION=$want/" "$deploy/.env"
  # our own hex703/* images cannot be pulled (they are built next): a pull error is expected
  step "pull the new images" sh -c "${compose[*]} pull -q || true"
  step "build our images" "${compose[@]}" build
  step "start the stack" "${compose[@]}" up -d --wait --wait-timeout 900
  status running "compare the inventory"
  [ "$plan" = 1 ] && { echo "run: $deploy/inventory.sh compare $before"; return; }
  local out code=0
  out=$("$deploy/inventory.sh" compare "$before" 2>&1) || code=$?
  echo "$out" >>"$dir/upgrade.log"
  case $code in
    0) status "done" "upgraded to $want" "nothing was lost" ;;
    1) status "done" "upgraded to $want" "$(tail -1 <<<"$out"); see deploy/upgrade/upgrade.log" ;;
    *) status failed "compare the inventory" "the check could not run; see deploy/upgrade/upgrade.log" ;;
  esac
  do_check || true
}

run() {
  case ${1:-} in
    check) [ $# -eq 1 ] || usage; do_check ;;
    upgrade) [ $# -eq 2 ] || usage; do_upgrade "$2" ;;
    *) usage ;;
  esac
}

if [ "${1:-}" = --from-request ]; then
  [ $# -eq 1 ] || usage
  [ -e "$dir/request" ] || exit 0 # the path unit fires on delete too
  line=$(head -c 64 "$dir/request" | head -1 | tr -d '\r')
  [ "$plan" = 1 ] || rm -f "$dir/request"
  [[ $line =~ ^(check|upgrade\ [0-9.]+)$ ]] || { echo "refused request: '$line'" >&2; exit 2; }
  # shellcheck disable=SC2086 # one or two words, checked above
  set -- $line
fi
[ $# -ge 1 ] || usage
[ "$plan" = 1 ] || mkdir -p "$dir"
exec 9>"${HEX_UPGRADE_LOCK:-$dir/.lock}"
flock -n 9 || { echo "an upgrade or check is already running" >&2; exit 1; }
run "$@"
