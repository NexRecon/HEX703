#!/usr/bin/env bash
# Offline tests for inventory.sh: argument checks and the placeholder-token refusal (no Docker). Run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
export HEX_DEPLOY_DIR="$t"
mkdir -p "$t/secrets" && : >"$t/.env"
code() { set +e; "$here/inventory.sh" "$@" >/dev/null 2>&1; echo $?; set -e; }

[ "$(code)" = 2 ] || fail "no arguments accepted"
[ "$(code save)" = 2 ] || fail "save without a file accepted"
[ "$(code wipe x)" = 2 ] || fail "unknown command accepted"
[ "$(code compare "$t/none.json")" = 2 ] || fail "compare without a saved inventory accepted"
printf 'APP__ADMIN__TOKEN=CHANGE_ME\n' >"$t/secrets/opencti.env"
[ "$(code save "$t/x.json")" = 1 ] || fail "a placeholder admin token was used"
[ ! -e "$t/x.json" ] && [ ! -e "$t/x.json.partial" ] || fail "a refused save left a file"
echo "inventory.sh: ok"
