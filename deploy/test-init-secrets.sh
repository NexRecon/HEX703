#!/usr/bin/env bash
# Tests for init-secrets.sh, run by CI: fresh create, keep on re-run, refuse partial state,
# shared values agree, permissions, nothing secret printed, raw token added to older installs.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
new() { local d; d=$(mktemp -d -p "$tmp"); cp "$here/init-secrets.sh" "$d/"; echo "$d"; }
val() { grep "^$2=" "$1" | cut -d= -f2-; }

d=$(new); out=$("$d/init-secrets.sh")
s=$d/secrets
[ "$(stat -c %a "$s")" = 700 ] || fail "secrets/ is not 700"
for f in opencti.env worker.env minio.env rabbitmq.env opencti_token; do
  [ "$(stat -c %a "$s/$f")" = 600 ] || fail "$f is not 600"
done
[ "$(val $s/opencti.env APP__ADMIN__TOKEN)" = "$(val $s/worker.env OPENCTI_TOKEN)" ] || fail "admin token differs"
[ "$(cat $s/opencti_token)" = "$(val $s/worker.env OPENCTI_TOKEN)" ] || fail "opencti_token differs"
[ "$(val $s/opencti.env MINIO__SECRET_KEY)" = "$(val $s/minio.env MINIO_ROOT_PASSWORD)" ] || fail "minio password differs"
[ "$(val $s/opencti.env RABBITMQ__PASSWORD)" = "$(val $s/rabbitmq.env RABBITMQ_DEFAULT_PASS)" ] || fail "rabbitmq password differs"
grep -qF "$(val $s/opencti.env APP__ADMIN__PASSWORD)" <<<"$out" && fail "a value was printed"

before=$(cat "$s"/*); "$d/init-secrets.sh" >/dev/null
[ "$before" = "$(cat "$s"/*)" ] || fail "re-run changed existing secrets"
rm "$s/opencti_token"; "$d/init-secrets.sh" >/dev/null # an install from before the file
[ "$(cat $s/opencti_token)" = "$(val $s/worker.env OPENCTI_TOKEN)" ] || fail "opencti_token not added to an older install"

echo key > "$s/extra.key"; rm "$s/worker.env"; before=$(cat "$s"/*)
if "$d/init-secrets.sh" >/dev/null 2>&1; then fail "partial state was accepted"; fi
[ "$before" = "$(cat "$s"/*)" ] || fail "partial run changed files"

d=$(new); mkdir -p "$d/secrets"; echo key > "$d/secrets/extra.key"
"$d/init-secrets.sh" >/dev/null && [ -s "$d/secrets/opencti.env" ] || fail "extra file blocked a fresh create"
echo "init-secrets.sh: all tests passed"
