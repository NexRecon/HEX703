#!/usr/bin/env bash
# One-click update, server side (#170). The settings page's Upgrade tab can only write a
# request file in deploy/upgrade/request/ (the one folder it can write); this root job does the
# work and reports in deploy/upgrade/state/ (root-owned, read-only for the page). Root never
# writes where the page can, and moves the request out before reading it (no symlink tricks).
#   check            running and newest OpenCTI, the HEX703 release to install -> status.json
#   upgrade <release>  only the newest HEX703 release (git tag release/<release>) whose SSH
#                    signature is by a key in /etc/hex703/release_signers (#228), also when OpenCTI
#                    stays the same; only with backups on and every .env key its compose file
#                    needs (#192): pull, inventory save, backup, pull images, build, bump, up,
#                    inventory compare; a loss found by the compare is a failure
#   --from-request   take deploy/upgrade/request/request ("check" or "upgrade <release>"), run it
#   --plan ...       print what would run, run nothing (tests)
# usage: sudo deploy/upgrade.sh check | upgrade <release> | --from-request | --plan <args>
# It never rolls back on its own: on failure the status says which step; docs/runbook.md says how.
set -euo pipefail
shopt -s inherit_errexit
export LC_ALL=C # [0-9] is ASCII only
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
repo=$(dirname "$deploy")
inbox="$deploy/upgrade/request" # the settings page writes here
dir="$deploy/upgrade/state"      # root writes here; the page mounts it read-only
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"

usage() { echo "usage: sudo deploy/upgrade.sh check | upgrade <release> | --from-request | --plan <args>" >&2; exit 2; }
plan=0
if [ "${1:-}" = --plan ]; then plan=1; shift; fi
version_ok() { [[ $1 =~ ^[0-9]{1,4}\.[0-9]{1,8}\.[0-9]{1,8}$ ]]; }
release_ok() { [[ $1 =~ ^20[0-9]{2}\.[0-9]{2}\.[0-9]{2}(\.[0-9]{1,3})?$ ]]; } # a date, .2 for a second one that day
newer() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" = "$1" ]; } # newer A B: A > B

# --- the versions (tests set HEX_TEST_* instead of asking OpenCTI and Docker Hub)
owner=$(conf HEX_UID 1000)
[[ $owner =~ ^[0-9]+$ && $owner -gt 0 ]] || { echo "HEX_UID must be the deploy user's uid, not root" >&2; exit 2; }
as_owner() { if [ "$(id -u)" = "$owner" ]; then "$@"; else sudo -u "#$owner" "$@"; fi; } # git: never root
running() {
  [ -n "${HEX_TEST_RUNNING:-}" ] && { echo "$HEX_TEST_RUNNING"; return; }
  api_init >/dev/null && gql '{ about { version } }' | jq -r '.data.about.version'
}
signers=${HEX_SIGNERS:-/etc/hex703/release_signers} # who may sign releases (docs/runbook.md)
signers_ok() { # root's, and nobody else may write it or swap it
  local f
  for f in "$signers" "$(dirname "$signers")"; do
    [ -e "$f" ] && [ ! -L "$f" ] && [ "$(stat -c %u "$f")" = "$(id -u "${HEX_STATE_OWNER:-root}")" ] &&
      [ "$((8#$(stat -c %a "$f") & 8#022))" = 0 ] || return 1
  done
  [ -f "$signers" ]
}
# The release to install: "<release> <commit> <its OpenCTI version>", or nothing. The newest tag
# release/<release> signed by a trusted key; any other tag is named and passed over. The name is
# read from the signed text too (a signed tag can be copied under another name), and OpenPGP and
# X.509 signatures, which would be checked against other keys, never count. Fails (called in a
# condition, where errexit is off) when GitHub cannot be asked: what was fetched before may be gone.
release() {
  local refs ref name obj tag sha v
  [ -e "$signers" ] || [ -L "$signers" ] || { echo "no $signers: no release is trusted yet (docs/runbook.md, Signed releases)" >&2; return 0; }
  signers_ok || { echo "$signers must be a root-owned file in a root-owned folder (docs/runbook.md, Signed releases)" >&2; return 1; }
  as_owner git -C "$repo" fetch -q --prune --no-tags origin '+refs/tags/release/*:refs/hex703/release/*' ||
    { echo "the release tags could not be fetched" >&2; return 1; }
  refs=$(as_owner git -C "$repo" for-each-ref --format='%(refname)' refs/hex703/release/) || return 1
  for ref in $(sort -rV <<<"$refs"); do
    name=${ref#refs/hex703/release/}
    release_ok "$name" || { echo "release tag '$name' ignored: not a release name" >&2; continue; }
    obj=$(as_owner git -C "$repo" rev-parse --verify -q "$ref") || continue
    if ! as_owner git -C "$repo" -c gpg.ssh.allowedSignersFile="$signers" -c gpg.ssh.program=ssh-keygen \
      -c gpg.program=false -c gpg.openpgp.program=false -c gpg.x509.program=false \
      -c gpg.minTrustLevel=fully verify-tag "$obj" >/dev/null 2>&1; then
      echo "release tag '$name' refused: not signed by a key in $signers" >&2
      continue
    fi
    tag=$(as_owner git -C "$repo" cat-file tag "$obj")
    tag=${tag%%$'\n\n'*} # the header: what the tag says it is
    [ "$(sed -n 's/^tag //p' <<<"$tag")" = "release/$name" ] && [ "$(sed -n 's/^type //p' <<<"$tag")" = commit ] ||
      { echo "release tag '$name' refused: it is signed as another tag" >&2; continue; }
    sha=$(sed -n 's/^object //p' <<<"$tag")
    v=$(as_owner git -C "$repo" show "$sha:deploy/.env.example" | grep -E '^OPENCTI_VERSION=' | cut -d= -f2) || v=
    [[ $sha =~ ^[0-9a-f]{40}$ ]] && version_ok "$v" || { echo "release tag '$name' refused: no OpenCTI version in it" >&2; continue; }
    echo "$name $sha $v"
    return
  done
}
unfinished="$dir/unfinished" # the commit of an update that did not get to its end: it may be run again
ahead() { # the release commit $1 is newer than what is checked out, or its update did not finish
  local head
  head=$(as_owner git -C "$repo" rev-parse HEAD) || return 1
  if [ "$head" = "$1" ]; then [ -f "$unfinished" ] && [ "$(cat "$unfinished")" = "$1" ]; return; fi
  as_owner git -C "$repo" merge-base --is-ancestor "$head" "$1"
}
compose_at() { as_owner git -C "$repo" show "$1:deploy/docker-compose.yml"; } # the compose file of commit $1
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
  local r n rel name="" sha="" t="" ready=false
  r=$(running || true) n=$(newest)
  version_ok "$r" || { status failed "check: could not read the versions"; return 1; }
  rel=$(release) || { status failed "check: could not read the releases" "see journalctl -u hex703-upgrade-check -u hex703-upgrade"; return 1; }
  if [ -n "$rel" ]; then
    read -r name sha t <<<"$rel"
    ahead "$sha" && ! newer "$r" "$t" && ready=true
  fi
  version_ok "$n" || n=""
  [ "$plan" = 1 ] && { echo "running=$r release=$name tested=$t ready=$ready newest=$n"; return; }
  # tested: the release's OpenCTI
  write_status '$old + {running: $r, release: $rel, ready: $ready, tested: $t, newest: $n, checked: $at}
    + (if ($old.state // "") == "done" or (($old.state // "") == "failed" and (($old.step // "") | startswith("check: ") | not))
       then {} else {state: "idle", step: "", result: ""} end)' \
    --arg r "$r" --arg rel "$name" --argjson ready "$ready" --arg t "$t" --arg n "$n"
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
  local want=$1 r t="" sha="" name="" rel
  release_ok "$want" || refuse "'$want' is not a HEX703 release; check for updates first"
  r=$(running)
  rel=$(release) || refuse "could not read the releases"
  [ -z "$rel" ] || read -r name sha t <<<"$rel"
  [ -n "$name" ] || refuse "no release is signed by a trusted key"
  [ "$want" = "$name" ] || refuse "$want is not the newest release signed by a trusted key ($name)"
  ahead "$sha" || refuse "release $want is not newer than the installed code"
  version_ok "$r" && ! newer "$r" "$t" || refuse "release $want runs OpenCTI $t, older than the running $r"
  # checked before anything changes: no fresh backup, or a key the new code needs, is a refusal
  [ "$(conf BACKUP_ENABLED true)" = true ] || refuse "backups are off (BACKUP_ENABLED=false): an update needs a fresh one"
  local missing
  missing=$(missing_keys "$sha")
  [ -z "$missing" ] || refuse "deploy/.env lacks $missing, which the release needs: add it (deploy/.env.example), then update"
  local stamp before
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  before="$repo/backups/inventory-before-$stamp.json"
  local compose=(docker compose -f "$deploy/docker-compose.yml")
  [ "$plan" = 1 ] || echo "$sha" >"$unfinished"
  step "get the release" as_owner git -C "$repo" merge -q --ff-only "$sha" # the commit that was signed
  step "save the inventory" "$deploy/inventory.sh" save "$before"
  step "back up" "$deploy/backup.sh"
  # pull and build for the new version first (the shell's value wins over .env); .env changes
  # only once the images exist, so a failed build leaves .env and the stack as they were
  # our own hex703/* images cannot be pulled (they are built next): a pull error is expected
  step "pull the new images" sh -c "OPENCTI_VERSION=$t ${compose[*]} pull -q || true"
  step "build our images" env OPENCTI_VERSION="$t" "${compose[@]}" build
  step "set OPENCTI_VERSION=$t" sed -i "s/^OPENCTI_VERSION=.*/OPENCTI_VERSION=$t/" "$deploy/.env"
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
  [ "$plan" = 1 ] || [ "$code" -gt 1 ] || rm -f "$unfinished" # it runs, whatever the compare found
  case $code in
    0) status "done" "upgraded to $want (OpenCTI $t)" "nothing was lost" ;;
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
