#!/usr/bin/env bash
# Offline tests for connector-user.sh against a fake OpenCTI (curl replaced on PATH). Run by CI.
# Checks: only the intended capabilities, a service account outside the default groups, the
# token in a 600 file and never printed, kept on re-run, bad input and placeholders refused.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
export HEX_DEPLOY_DIR="$t" HEX_API_WAIT=5 FAKE_LOG="$t/requests"
mkdir -p "$t/secrets" "$t/bin"
echo "OPENCTI_PORT=8080" >"$t/.env"

# Fake OpenCTI: answers by what the query asks, logs every request body. Nothing exists yet.
cat >"$t/bin/curl" <<'EOF'
#!/usr/bin/env bash
body=$(cat); echo "$body" >>"$FAKE_LOG"
q=$(jq -r .query <<<"$body")
case $q in
  *"about {"*) echo '{"data":{"about":{"version":"7"}}}' ;;
  *"roles(search"*) echo '{"data":{"roles":{"edges":[]}}}' ;;
  *roleAdd*) echo '{"data":{"roleAdd":{"id":"role-1"}}}' ;;
  *"capabilities(first"*) echo '{"data":{"capabilities":{"edges":[{"node":{"id":"c-bypass","name":"BYPASS"}},{"node":{"id":"c-know","name":"KNOWLEDGE"}},{"node":{"id":"c-upd","name":"KNOWLEDGE_KNUPDATE"}},{"node":{"id":"c-del","name":"KNOWLEDGE_KNUPDATE_KNDELETE"}},{"node":{"id":"c-labels","name":"SETTINGS_SETLABELS"}},{"node":{"id":"c-token","name":"APIACCESS_USETOKEN"}}]}}}' ;;
  *roleEdit*) echo '{"data":{"roleEdit":{"relationAdd":{"id":"x"}}}}' ;;
  *"groups(search"*) echo '{"data":{"groups":{"edges":[]}}}' ;;
  *groupAdd*) echo '{"data":{"groupAdd":{"id":"group-1"}}}' ;;
  *groupEdit*) echo '{"data":{"groupEdit":{"relationAdd":{"id":"x"}}}}' ;;
  *"markingDefinitions(first"*) echo '{"data":{"markingDefinitions":{"edges":[{"node":{"id":"m-clear","definition":"TLP:CLEAR"}}]}}}' ;;
  *labelAdd*) echo '{"data":{"labelAdd":{"id":"l-1"}}}' ;;
  *"users(search"*) echo '{"data":{"users":{"edges":[]}}}' ;;
  *userAdd*) echo '{"data":{"userAdd":{"id":"user-1"}}}' ;;
  *userEdit*) echo '{"data":{"userEdit":{"relationAdd":{"id":"x"}}}}' ;;
  *userAdminTokenAdd*) echo '{"data":{"userAdminTokenAdd":{"plaintext_token":"FAKE-SECRET-TOKEN"}}}' ;;
  *) echo "{\"errors\":[{\"message\":\"fake: unexpected query\"}]}" ;;
esac
EOF
chmod +x "$t/bin/curl"
export PATH="$t/bin:$PATH"
run() { "$here/connector-user.sh" "$@"; }

# Refusals before any API call.
run "Bad Name" >/dev/null 2>&1 && fail "accepted an invalid connector name"
echo "APP__ADMIN__TOKEN=CHANGE_ME_token" >"$t/secrets/opencti.env"
out=$(run telegram 2>&1) && fail "ran with a placeholder admin token"
grep -q placeholder <<<"$out" || fail "placeholder token not named: $out"
[ ! -e "$FAKE_LOG" ] || fail "called the API before the checks"

echo "APP__ADMIN__TOKEN=admin-token" >"$t/secrets/opencti.env"
out=$(run telegram telegram asset-match)
tok="$t/secrets/connector_telegram_token"
[ "$(cat "$tok")" = FAKE-SECRET-TOKEN ] || fail "token file does not hold the token"
[ "$(stat -c %a "$tok")" = 600 ] || fail "token file is not 600"
grep -q FAKE-SECRET-TOKEN <<<"$out" && fail "the token was printed"
caps=$(jq -r 'select(.query | test("roleEdit")) | .variables.c' "$FAKE_LOG" | sort | tr '\n' ' ')
[ "$caps" = "c-know c-token c-upd " ] || fail "role got capabilities '$caps', want KNOWLEDGE, KNOWLEDGE_KNUPDATE, APIACCESS_USETOKEN"
jq -e 'select(.query | test("userAdd")) | .variables.i | .user_service_account and .prevent_default_groups and .groups == ["group-1"]' "$FAKE_LOG" >/dev/null ||
  fail "user is not a service account in only the connector group"
jq -e 'select(.query | test("groupEdit")) | select(.variables.m == "m-clear")' "$FAKE_LOG" >/dev/null || fail "group may not read the marking"
[ "$(jq -r 'select(.query | test("labelAdd")) | .variables.v' "$FAKE_LOG" | tr '\n' ' ')" = "telegram asset-match " ] || fail "labels not created"

: >"$FAKE_LOG"
out=$(run telegram)
grep -q '^kept    secrets/connector_telegram_token' <<<"$out" || fail "re-run did not keep the token: $out"
grep -q userAdminTokenAdd "$FAKE_LOG" && fail "re-run created a second token"
[ "$(cat "$tok")" = FAKE-SECRET-TOKEN ] || fail "re-run changed the token file"
echo "connector-user.sh: all tests passed"
