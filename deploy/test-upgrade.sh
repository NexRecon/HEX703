#!/usr/bin/env bash
# Offline tests for upgrade.sh (--plan: no OpenCTI, no git, no Docker, no network). Run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
export HEX_DEPLOY_DIR="$t/deploy" HEX_UPGRADE_LOCK="$t/lock"
mkdir -p "$t/deploy/upgrade" && printf 'HEX_UID=1000\n' >"$t/deploy/.env"
export HEX_TEST_RUNNING=7.261109.0 HEX_TEST_TESTED=7.261127.0 HEX_TEST_NEWEST=7.261201.0
up() { "$here/upgrade.sh" --plan "$@"; }
code() { set +e; up "$@" >/dev/null 2>&1; echo $?; set -e; }

out=$(up check)
grep -qx 'running=7.261109.0 tested=7.261127.0 newest=7.261201.0' <<<"$out" || fail "check: $out"

out=$(up upgrade 7.261127.0)
order=$(grep '^run: ' <<<"$out" | sed -E 's/^run: //')
grep -q 'git -C .* pull' <<<"$(sed -n 1p <<<"$order")" || fail "the code is not pulled first: $order"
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
printf 'upgrade 7.261127.0; rm -rf /\n' >"$t/deploy/upgrade/request"
[ "$(code --from-request)" = 2 ] || fail "accepted a request with extra text"
printf 'reboot\n' >"$t/deploy/upgrade/request"
[ "$(code --from-request)" = 2 ] || fail "accepted an unknown request"
printf 'check\n' >"$t/deploy/upgrade/request"
grep -q '^running=' <<<"$(up --from-request)" || fail "a check request did not run the check"
printf 'upgrade 7.261127.0\n' >"$t/deploy/upgrade/request"
grep -q 'inventory.sh compare' <<<"$(up --from-request)" || fail "an upgrade request did not plan the upgrade"
echo "upgrade.sh: ok"
