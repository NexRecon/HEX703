#!/usr/bin/env bash
# Offline tests for upgrade.sh (--plan: no OpenCTI, no git, no Docker, no network). Run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
export HEX_DEPLOY_DIR="$t/deploy" HEX_UPGRADE_LOCK="$t/lock"
mkdir -p "$t/deploy/upgrade/request" "$t/deploy/upgrade/state" && printf 'HEX_UID=%s\n' "$(id -u)" >"$t/deploy/.env"
HEX_STATE_OWNER=$(id -u)
export HEX_STATE_OWNER HEX_LOCK_WAIT=5 # tests run unprivileged
export HEX_TEST_RUNNING=7.261109.0 HEX_TEST_TESTED=7.261127.0 HEX_TEST_NEWEST=7.261201.0
up() { "$here/upgrade.sh" --plan "$@"; }
code() { set +e; up "$@" >/dev/null 2>&1; echo $?; set -e; }

out=$(up check)
grep -qx 'running=7.261109.0 tested=7.261127.0 newest=7.261201.0' <<<"$out" || fail "check: $out"

out=$(up upgrade 7.261127.0)
order=$(grep '^run: ' <<<"$out" | sed -E 's/^run: //')
grep -q 'git -C .* merge -q --ff-only 0000000' <<<"$(sed -n 1p <<<"$order")" || fail "the checked commit is not taken first: $order"
grep -q 'inventory.sh save' <<<"$(sed -n 2p <<<"$order")" || fail "the inventory is not saved before the backup"
grep -q 'backup.sh' <<<"$(sed -n 3p <<<"$order")" || fail "no backup before the bump"
grep -q 'OPENCTI_VERSION=7.261127.0' <<<"$out" || fail "the version is not set"
grep -q 'inventory.sh compare' <<<"$(grep '^run: ' <<<"$out" | tail -1)" || fail "no compare at the end"
grep -q 'up -d --wait' <<<"$out" && grep -q ' build' <<<"$out" || fail "no build and up"

[ "$(code upgrade 7.261201.0)" = 1 ] || fail "upgraded to a version that is not the tested one"
[ "$(HEX_TEST_RUNNING=7.261127.0 code upgrade 7.261127.0)" = 1 ] || fail "upgraded to the running version"
[ "$(HEX_TEST_RUNNING=7.261200.0 code upgrade 7.261127.0)" = 1 ] || fail "downgraded"
[ "$(code upgrade 7.2)" = 2 ] || fail "accepted a malformed version"
[ "$(code)" = 2 ] && [ "$(code bogus)" = 2 ] && [ "$(code check extra)" = 2 ] || fail "accepted bad arguments"

[ "$(code --from-request)" = 0 ] || fail "no request is not a no-op"
printf 'upgrade 7.261127.0; rm -rf /\n' >"$t/deploy/upgrade/request/request"
[ "$(code --from-request)" = 2 ] || fail "accepted a request with extra text"
printf 'reboot\n' >"$t/deploy/upgrade/request/request"
[ "$(code --from-request)" = 2 ] || fail "accepted an unknown request"
printf 'check\n' >"$t/deploy/upgrade/request/request"
grep -q '^running=' <<<"$(up --from-request)" || fail "a check request did not run the check"
printf 'upgrade 7.261127.0\n' >"$t/deploy/upgrade/request/request"
grep -q 'inventory.sh compare' <<<"$(up --from-request)" || fail "an upgrade request did not plan the upgrade"

# real runs (no --plan): the request is moved out and checked, status.json is written for the page
real() { set +e; "$here/upgrade.sh" "$@" >/dev/null 2>&1; echo $?; set -e; }
rm -f "$t/deploy/upgrade/request/request" # --plan copies the request instead of moving it
echo "precious" >"$t/target"
ln -s "$t/target" "$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 2 ] || fail "a symlinked request was accepted"
[ "$(cat "$t/target")" = precious ] && [ ! -e "$t/deploy/upgrade/request/request" ] || fail "a symlink touched its target"
mkdir "$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 2 ] && [ -z "$(ls -A "$t/deploy/upgrade/state")" ] || fail "a folder request was not refused and cleaned"
mkfifo "$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 2 ] || fail "a pipe as request was accepted"
head -c 200 /dev/zero | tr '\0' 'a' >"$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 2 ] || fail "a long request was accepted"
printf '{"state":"running","step":"back up"}' >"$t/deploy/upgrade/state/status.json"
printf 'check\n' >"$t/deploy/upgrade/request/request"
[ "$(real --from-request)" = 0 ] || fail "a real check request failed"
s="$t/deploy/upgrade/state/status.json"
[ "$(jq -r .running "$s")/$(jq -r .tested "$s")/$(jq -r .newest "$s")" = 7.261109.0/7.261127.0/7.261201.0 ] || fail "status: $(cat "$s")"
[ "$(jq -r .state "$s")" = failed ] && jq -r .step "$s" | grep -q 'interrupted during: back up' || fail "a killed run still shows running"
[ "$(stat -c %a "$s")" = 644 ] || fail "status.json is not readable by the page"
[ "$(HEX_STATE_OWNER=root real check)" = 2 ] || fail "ran with a deploy/upgrade not owned by root"
echo "upgrade.sh: ok"
