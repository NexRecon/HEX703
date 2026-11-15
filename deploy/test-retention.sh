#!/usr/bin/env bash
# Offline tests for retention.sh switches (--plan: no API, no Docker). Run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
export HEX_DEPLOY_DIR="$t"
plan() { printf '%b' "$1" >"$t/.env"; "$here/retention.sh" --plan; }

out=$(plan '')
grep -qx 'knowledge: off' <<<"$out" || fail "data retention is not off by default"
grep -qx 'workbench: older than 7 days' <<<"$out" || fail "temp default is not 7 days"
grep -qx 'docker-temp: unused images and build cache older than 7 days' <<<"$out" || fail "docker temp default"
grep -qx 'history: off' <<<"$out" && grep -qx 'file: off' <<<"$out" || fail "file/history not off by default"

out=$(plan 'RETENTION_DATA_DAYS="30"  # a month\nRETENTION_DATA_TYPES=Report, Indicator\n')
grep -qx 'knowledge: older than 30 days types=Report, Indicator keep=hex-keep,hex-watch' <<<"$out" ||
  fail "data rule or keep-list missing: $out"

out=$(plan 'RETENTION_TEMP_DAYS=0\n')
grep -qx 'workbench: off' <<<"$out" && grep -qx 'docker-temp: off' <<<"$out" || fail "temp switch did not turn off"

for bad in 'RETENTION_DATA_DAYS=30\n' 'RETENTION_DATA_DAYS=30d\nRETENTION_DATA_TYPES=Report\n' 'RETENTION_TEMP_DAYS=-1\n'; do
  if plan "$bad" >/dev/null 2>&1; then fail "accepted: $bad"; fi
done
for bad in 'RETENTION_DATA_DAYS=30\nRETENTION_DATA_TYPES=","\n' 'RETENTION_DATA_DAYS=30\nRETENTION_DATA_TYPES="Report,"\n'; do
  if plan "$bad" >/dev/null 2>&1; then fail "accepted empty type entry: $bad"; fi
done
if "$here/retention.sh" --bogus >/dev/null 2>&1; then fail "accepted an unknown flag"; fi

# The API part fails closed: unreachable OpenCTI or a placeholder token stops before any rule change.
mkdir -p "$t/secrets"
printf 'OPENCTI_PORT=9\nRETENTION_DATA_DAYS=30\nRETENTION_DATA_TYPES=Report\n' >"$t/.env"
echo "APP__ADMIN__TOKEN=CHANGE_ME_token" >"$t/secrets/opencti.env"
out=$("$here/retention.sh" 2>&1) && fail "ran with a placeholder token"
grep -q placeholder <<<"$out" || fail "placeholder token not named: $out"
echo "APP__ADMIN__TOKEN=00000000-0000-4000-8000-000000000000" >"$t/secrets/opencti.env"
for m in "" --dry-run; do
  out=$(HEX_API_WAIT=1 "$here/retention.sh" $m 2>&1) && fail "succeeded with no OpenCTI ($m)"
  grep -q 'did not answer' <<<"$out" || fail "unreachable API not reported ($m): $out"
  grep -q 'rule set' <<<"$out" && fail "changed a rule with no OpenCTI ($m)"
done
echo "retention.sh: all tests passed"
