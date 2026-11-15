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
if "$here/retention.sh" --bogus >/dev/null 2>&1; then fail "accepted an unknown flag"; fi
echo "retention.sh: all tests passed"
