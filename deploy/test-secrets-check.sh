#!/usr/bin/env bash
# Tests for the secrets-check service in docker-compose.yml, run by CI (needs Docker):
# a core placeholder blocks the stack, a connector placeholder does not, no env files fails.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
d=$(mktemp -d)
trap 'docker compose -p "hexsc$$" -f "$d/docker-compose.yml" down -v >/dev/null 2>&1; rm -rf "$d"' EXIT
cp "$here/docker-compose.yml" "$d/"
cp "$here/.env.example" "$d/.env"
mkdir -m 700 "$d/secrets"
# rc: 0 pass, 1 placeholder found, 2 cannot read (exact codes, so a compose error cannot pass)
rc() { docker compose -p "hexsc$$" -f "$d/docker-compose.yml" run --rm --no-deps secrets-check >/dev/null 2>&1 && echo 0 || echo $?; }

[ "$(rc)" = 2 ] || fail "no env files at all did not fail closed (2)"
for f in opencti worker minio rabbitmq; do echo "KEY=filled" >"$d/secrets/$f.env"; done
[ "$(rc)" = 0 ] || fail "blocked with every core file filled"
printf 'CHANGE_ME' >"$d/secrets/leakradar_token"
[ "$(rc)" = 0 ] || fail "an unfilled connector key blocked the stack"
echo "APP__ADMIN__TOKEN=CHANGE_ME_token" >"$d/secrets/opencti.env"
[ "$(rc)" = 1 ] || fail "a core placeholder was not reported (1)"
echo "secrets-check: all tests passed"
