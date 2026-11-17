#!/usr/bin/env bash
# Offline tests for connector-user.sh against a fake OpenCTI (curl replaced on PATH). Run by CI.
# Checks: only the intended capabilities, a service account outside the default groups, the
# token in a 600 file and never printed, kept on re-run, bad input and placeholders refused.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
export HEX_DEPLOY_DIR="$t" HEX_API_WAIT=5 FAKE_LOG="$t/requests" FAKE_STATE="$t/state"
mkdir -p "$t/secrets" "$t/bin" "$t/state"
echo "OPENCTI_PORT=8080" >"$t/.env"

# Fake OpenCTI: answers by what the query asks and logs every request body. It remembers what
# was created (role, group, user, capabilities, roles, markings, memberships); every search also
# returns a near-miss decoy, so the exact-name filter and the skip-if-present paths are exercised.
cat >"$t/bin/curl" <<'EOF'
#!/usr/bin/env bash
body=$(cat); echo "$body" >>"$FAKE_LOG"
q=$(jq -r .query <<<"$body"); s="$FAKE_STATE"
has() { [ -e "$s/$1" ]; }
list() { jq -Rn --arg k "$2" '[inputs | select(length > 0) | {($k): .}]' <"$s/$1" 2>/dev/null || echo '[]'; }
case $q in
  *"about {"*) echo '{"data":{"about":{"version":"7"}}}' ;;
  *"roles(search"*)
    if [ "$(jq -r .variables.s <<<"$body")" = Connector ]; then
      if [ -n "${FAKE_NO_BUILTIN:-}" ]; then echo '{"data":{"roles":{"edges":[]}}}'; else
      echo '{"data":{"roles":{"edges":[{"node":{"id":"role-c","name":"Connector","capabilities":[{"name":"CONNECTORAPI"}]}}]}}}'; fi; exit 0
    fi
    mine='[]'; has role && mine=$(jq -nc --argjson c "$(list caps name)" '[{node: {id: "role-1", name: "hex703 connector", capabilities: $c}}]')
    jq -nc --argjson m "$mine" '{data: {roles: {edges: ([{node: {id: "decoy", name: "hex703 connector old", capabilities: []}}] + $m)}}}' ;;
  *roleAdd*) touch "$s/role"; echo '{"data":{"roleAdd":{"id":"role-1"}}}' ;;
  *"capabilities(first"*) echo '{"data":{"capabilities":{"edges":[{"node":{"id":"c-bypass","name":"BYPASS"}},{"node":{"id":"c-know","name":"KNOWLEDGE"}},{"node":{"id":"c-upd","name":"KNOWLEDGE_KNUPDATE"}},{"node":{"id":"c-del","name":"KNOWLEDGE_KNUPDATE_KNDELETE"}},{"node":{"id":"c-labels","name":"SETTINGS_SETLABELS"}},{"node":{"id":"c-token","name":"APIACCESS_USETOKEN"}},{"node":{"id":"c-taxii","name":"TAXIIAPI"}},{"node":{"id":"c-mod","name":"MODULES"}}]}}}' ;;
  *roleEdit*)
    declare -A n=([c-mod]=MODULES [c-taxii]=TAXIIAPI [c-know]=KNOWLEDGE [c-upd]=KNOWLEDGE_KNUPDATE [c-token]=APIACCESS_USETOKEN [c-del]=KNOWLEDGE_KNUPDATE_KNDELETE [c-labels]=SETTINGS_SETLABELS [c-bypass]=BYPASS)
    echo "${n[$(jq -r .variables.c <<<"$body")]}" >>"$s/caps"; echo '{"data":{"roleEdit":{"relationAdd":{"id":"x"}}}}' ;;
  *"groups(search"*)
    if [ "$(jq -r .variables.s <<<"$body")" = Connectors ]; then
      if [ -n "${FAKE_NO_GROUP:-}" ]; then echo '{"data":{"groups":{"edges":[]}}}'; exit 0; fi
      if [ -n "${FAKE_GROUP_NO_ROLE:-}" ]; then echo '{"data":{"groups":{"edges":[{"node":{"id":"group-c","name":"Connectors","roles":{"edges":[]},"allowed_marking":[]}}]}}}'; exit 0; fi
      echo '{"data":{"groups":{"edges":[{"node":{"id":"group-c","name":"Connectors","roles":{"edges":[{"node":{"id":"role-c"}}]},"allowed_marking":[]}}]}}}'; exit 0
    fi
    mine='[]'; has group && mine=$(jq -nc --argjson r "$(list roles id)" --argjson m "$(list marks id)" '[{node: {id: "group-1", name: "hex703 connectors", roles: {edges: ($r | map({node: .}))}, allowed_marking: $m}}]')
    jq -nc --argjson m "$mine" '{data: {groups: {edges: ([{node: {id: "decoy", name: "hex703 connectors x", roles: {edges: []}, allowed_marking: []}}] + $m)}}}' ;;
  *groupAdd*) touch "$s/group"; echo '{"data":{"groupAdd":{"id":"group-1"}}}' ;;
  *groupEdit*)
    r=$(jq -r '.variables.r // empty' <<<"$body"); m=$(jq -r '.variables.m // empty' <<<"$body")
    if [ -n "$r" ]; then echo "$r" >>"$s/roles"; fi
    if [ -n "$m" ]; then echo "$m" >>"$s/marks"; fi
    echo '{"data":{"groupEdit":{"relationAdd":{"id":"x"}}}}' ;;
  *"markingDefinitions(first"*) echo '{"data":{"markingDefinitions":{"edges":[{"node":{"id":"m-clear","definition":"TLP:CLEAR"}}]}}}' ;;
  *labelAdd*) echo '{"data":{"labelAdd":{"id":"l-1"}}}' ;;
  *"users(search"*)
    e=$(jq -r .variables.s <<<"$body"); conf=null; has conf && conf="{\"max_confidence\": $(cat "$s/conf")}"
    mine='[]'; has user && mine=$(jq -nc --arg e "$e" --argjson c "$conf" --argjson g "$(list groups id)" '[{node: {id: "user-1", user_email: $e, user_confidence_level: $c, groups: {edges: ($g | map({node: .}))}}}]')
    jq -nc --arg e "$e" --argjson m "$mine" '{data: {users: {edges: ([{node: {id: "decoy", user_email: ("x-" + $e), groups: {edges: []}}}] + $m)}}}' ;;
  *userAdminTokenAdd*) echo '{"data":{"userAdminTokenAdd":{"plaintext_token":"FAKE-SECRET-TOKEN"}}}' ;;
  *userAdd*) touch "$s/user"; jq -r '.variables.i.groups[]' <<<"$body" >>"$s/groups"
    c=$(jq -r '.variables.i.user_confidence_level.max_confidence // empty' <<<"$body"); if [ -n "$c" ]; then echo "$c" >"$s/conf"; fi
    echo '{"data":{"userAdd":{"id":"user-1"}}}' ;;
  *fieldPatch*) jq -r .variables.c.max_confidence <<<"$body" >"$s/conf"; echo '{"data":{"userEdit":{"fieldPatch":{"id":"user-1"}}}}' ;;
  *userEdit*) jq -r .variables.g <<<"$body" >>"$s/groups"; echo '{"data":{"userEdit":{"relationAdd":{"id":"x"}}}}' ;;
  *) echo '{"errors":[{"message":"fake: unexpected query"}]}' ;;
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
echo CHANGE_ME >"$t/secrets/connector_telegram_token"; chmod 644 "$t/secrets/connector_telegram_token"
out=$(run telegram telegram asset-match 2>&1)
tok="$t/secrets/connector_telegram_token"
[ "$(cat "$tok")" = FAKE-SECRET-TOKEN ] || fail "token file does not hold the token"
[ "$(stat -c %a "$tok")" = 600 ] || fail "token file is not 600 (it replaced a 644 placeholder)"
grep -q FAKE-SECRET-TOKEN <<<"$out" && fail "the token was printed (stdout or stderr)"
caps=$(jq -r 'select(.query | test("roleEdit")) | .variables.c' "$FAKE_LOG" | sort | tr '\n' ' ')
[ "$caps" = "c-know c-taxii c-token c-upd " ] || fail "role got capabilities '$caps', want KNOWLEDGE, KNOWLEDGE_KNUPDATE, APIACCESS_USETOKEN, TAXIIAPI"
jq -e 'select(.query | test("userAdd")) | .variables.i | .user_service_account and .prevent_default_groups and .groups == ["group-1"]' "$FAKE_LOG" >/dev/null ||
  fail "user is not a service account in only the connector group"
jq -e 'select(.query | test("groupEdit")) | select(.variables.m == "m-clear")' "$FAKE_LOG" >/dev/null || fail "group may not read the marking"
[ "$(jq -r 'select(.query | test("labelAdd")) | .variables.v' "$FAKE_LOG" | tr '\n' ' ')" = "telegram asset-match " ] || fail "labels not created"

: >"$FAKE_LOG"
out=$(run telegram 2>&1)
grep -q '^kept    secrets/connector_telegram_token' <<<"$out" || fail "re-run did not keep the token: $out"
grep -q userAdminTokenAdd "$FAKE_LOG" && fail "re-run created a second token"
again=$(jq -r '.query | scan("roleAdd|groupAdd|userAdd[(]|roleEdit|groupEdit|userEdit")' "$FAKE_LOG" | sort -u | tr '\n' ' ')
[ -z "$again" ] || fail "re-run changed what exists: $again"
[ "$(cat "$tok")" = FAKE-SECRET-TOKEN ] || fail "re-run changed the token file"
# --confidence: refused out of range; set on an existing user; left alone when it matches
run --confidence 101 telegram >/dev/null 2>&1 && fail "accepted --confidence 101"
: >"$FAKE_LOG"; run --confidence 100 telegram >/dev/null
[ "$(jq -r 'select(.query | test("fieldPatch")) | .variables.c.max_confidence' "$FAKE_LOG")" = 100 ] || fail "existing user's confidence not set"
: >"$FAKE_LOG"; run --confidence 100 telegram >/dev/null
grep -q fieldPatch "$FAKE_LOG" && fail "confidence patched although it already matched"
# a new user gets it at creation
rm -rf "$t/state"/* "$t/secrets/connector_nvd-kev_token"; : >"$FAKE_LOG"
run --confidence 100 nvd-kev >/dev/null
jq -e 'select(.query | test("userAdd")) | .variables.i | .user_email == "connector-nvd-kev@hex703.local" and .user_confidence_level.max_confidence == 100' "$FAKE_LOG" >/dev/null ||
  fail "new user not created with confidence 100"
grep -q fieldPatch "$FAKE_LOG" && fail "new user patched although created with the confidence"
# monitor (#21): its own role and group, connector and queue state only (no knowledge)
rm -rf "$t/state"/* "$t/secrets/connector_monitor_token"; : >"$FAKE_LOG"
run monitor >/dev/null
caps=$(jq -r 'select(.query | test("roleEdit")) | .variables.c' "$FAKE_LOG" | sort | tr '\n' ' ')
[ "$caps" = "c-know c-mod c-token c-upd " ] || fail "monitor role got capabilities '$caps', want MODULES, APIACCESS_USETOKEN, KNOWLEDGE, KNOWLEDGE_KNUPDATE"
jq -e 'select(.query | test("roleAdd")) | .variables.i.name == "hex703 monitor"' "$FAKE_LOG" >/dev/null || fail "monitor role not its own"
jq -e 'select(.query | test("groupAdd")) | .variables.i.name == "hex703 monitor"' "$FAKE_LOG" >/dev/null || fail "monitor group not its own"
# --official (#69): OpenCTI's own Connectors group, its role untouched, token as an env file
rm -rf "$t/state"/*; : >"$FAKE_LOG"
out=$(run --official mitre 2>&1)
env_file="$t/secrets/connector_mitre.env"
[ "$(cat "$env_file")" = "OPENCTI_TOKEN=FAKE-SECRET-TOKEN" ] || fail "official token file is not OPENCTI_TOKEN=<token>"
[ "$(stat -c %a "$env_file")" = 600 ] || fail "official token file is not 600"
grep -q FAKE-SECRET-TOKEN <<<"$out" && fail "the official token was printed"
jq -e 'select(.query | test("userAdd")) | .variables.i.groups == ["group-c"]' "$FAKE_LOG" >/dev/null || fail "official user not in the Connectors group"
changed=$(jq -r '.query | scan("roleAdd|roleEdit|groupAdd|has-role")' "$FAKE_LOG" | sort -u | tr '\n' ' ')
[ -z "$changed" ] || fail "--official changed OpenCTI's role or group: $changed"
: >"$FAKE_LOG"; out=$(run --official mitre 2>&1)
grep -q '^kept    secrets/connector_mitre.env' <<<"$out" || fail "official re-run did not keep the token: $out"
rm -rf "$t/state"/*
FAKE_NO_BUILTIN=1 run --official epss >/dev/null 2>&1 && fail "--official ran without OpenCTI's built-in Connector role"
FAKE_NO_GROUP=1 run --official epss >/dev/null 2>&1 && fail "--official ran without OpenCTI's built-in Connectors group"
: >"$FAKE_LOG"; FAKE_GROUP_NO_ROLE=1 run --official epss >/dev/null 2>&1 && fail "--official ran with a Connectors group lacking its role"
grep -q has-role "$FAKE_LOG" && fail "--official added a role to OpenCTI's own group"
# confidence 100 for official users, and a malformed token file is replaced, not kept
rm -rf "$t/state"/*; : >"$FAKE_LOG"; run --official kev >/dev/null
jq -e 'select(.query | test("userAdd")) | .variables.i.user_confidence_level.max_confidence == 100' "$FAKE_LOG" >/dev/null || fail "official user not at confidence 100"
echo "OPENCTI_TOKEN=" >"$t/secrets/connector_kev.env"; out=$(run --official kev 2>&1)
grep -q '^created secrets/connector_kev.env' <<<"$out" || fail "a malformed official token file was kept: $out"
echo "connector-user.sh: all tests passed"
