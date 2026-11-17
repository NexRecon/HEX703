#!/usr/bin/env bash
# Give one of our connectors its own OpenCTI user and API token (#85), so it never holds the
# admin token. Role "hex703 connector": read and create/update knowledge and read the live
# streams it is a member of, nothing else (no delete, merge, markings, settings or users). Group "hex703 connectors" with that role. User:
# a service account connector-<name>@hex703.local in that group only. Its token goes to
# secrets/connector_<name>_token (600) and is never printed.
# The group may read every marking that exists when this runs (official data is TLP:CLEAR;
# watchlist terms may carry any marking); a re-run adds markings created since. Reading is
# not what a leaked connector token must be kept from: deleting, merging and admin are.
# Labels the connector puts on its objects are created here as the admin: the role has no
# "Manage labels" (that could rename hex-watch), and OpenCTI drops a label it may not create.
# Re-running keeps what exists: it adds a missing capability or membership and creates a token
# only when the token file is missing. To rotate: delete the file, revoke the old token in
# OpenCTI (Settings > Security > Users > the user), run again.
# usage: deploy/connector-user.sh [--confidence N] [--official] <name> [label ...]
#   e.g. deploy/connector-user.sh telegram telegram asset-match
#   --confidence: the user's own confidence (0-100) instead of the group's 75. Needed by a
#   connector that updates official data, which is stored at 100 (nvd-kev, #77): OpenCTI
#   refuses an update from a user with lower confidence than the object.
#   --official: for an official OpenCTI connector (#69), e.g. `--official mitre`. The user joins
#   OpenCTI's own "Connectors" group (role "Connector": register as a connector, import,
#   enrich, labels and markings; no BYPASS, users or settings). The script never creates that
#   role or group nor changes the role; like its own group, the group may read every marking
#   (connectors apply TLP markings to what they import). Official connectors read OPENCTI_TOKEN from the environment, so the
#   token goes to secrets/connector_<name>.env as OPENCTI_TOKEN=... (600), never printed.
set -euo pipefail
shopt -s inherit_errexit # a failed API call inside $(...) must stop the script, never yield ""
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"

confidence="" official=""
while [[ ${1:-} == --* ]]; do
  case $1 in
    --confidence)
      confidence=${2:-}
      [[ $confidence =~ ^([0-9]|[1-9][0-9]|100)$ ]] || { echo "--confidence takes 0-100" >&2; exit 2; }
      shift 2 ;;
    --official) official=1; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done
name=${1:-}
[[ $name =~ ^[a-z][a-z0-9-]{1,30}$ ]] || { echo "usage: $0 [--confidence N] [--official] <connector name> [label ...], e.g. telegram telegram asset-match" >&2; exit 2; }
labels=("${@:2}")
role_name="hex703 connector"
group_name="hex703 connectors"
email="connector-$name@hex703.local"
token_file="$deploy/secrets/connector_${name}_token"
# TAXIIAPI ("Access data sharing"): read the live streams and TAXII collections the user is a
# named member of (services/alerting reads one, #16); it opens no data KNOWLEDGE does not.
caps=(KNOWLEDGE KNOWLEDGE_KNUPDATE APIACCESS_USETOKEN TAXIIAPI)
role_desc="HEX703 connectors (deploy/connector-user.sh): read and create/update knowledge only"
if [ "$name" = monitor ]; then # the stack monitor (#21) reads connector and queue state:
  # MODULES ("Access to connectors"), and writes its alert notes (#17): KNOWLEDGE(_KNUPDATE).
  # No delete, merge or admin, and no live streams; its own role and group.
  role_name="hex703 monitor" group_name="hex703 monitor"
  caps=(MODULES APIACCESS_USETOKEN KNOWLEDGE KNOWLEDGE_KNUPDATE)
  role_desc="HEX703 stack monitor (deploy/connector-user.sh monitor): connector and queue state, its alert notes"
fi
if [ -n "$official" ]; then # OpenCTI's own role and group, used as they are (#69)
  role_name="Connector" group_name="Connectors" caps=()
  confidence=${confidence:-100} # official data is stored at 100; not left to the group's level
  token_file="$deploy/secrets/connector_${name}.env"
fi

api_init
v() { jq -n "$@"; } # build a variables object

# Find by exact name: search is fuzzy, so filter the hits.
role=$(gql 'query($s: String) { roles(search: $s, first: 50) { edges { node { id name capabilities { name } } } } }' "$(v --arg s "$role_name" '{s: $s}')" |
  jq -c --arg n "$role_name" '[.data.roles.edges[].node | select(.name == $n)][0] // empty')
if [ -z "$role" ] && [ -n "$official" ]; then
  echo "OpenCTI's built-in role '$role_name' is missing: not creating one (check Settings > Security > Roles)" >&2; exit 1
fi
if [ -z "$role" ]; then
  id=$(gql 'mutation($i: RoleAddInput!) { roleAdd(input: $i) { id } }' "$(v --arg n "$role_name" '{i: {name: $n, description: $d}}' --arg d "$role_desc")" | jq -er .data.roleAdd.id)
  role=$(jq -nc --arg id "$id" '{id: $id, capabilities: []}')
  echo "created role '$role_name'"
fi
role_id=$(jq -r .id <<<"$role")
all=$(gql 'query { capabilities(first: 500) { edges { node { id name } } } }')
for c in "${caps[@]}"; do
  jq -e --arg c "$c" 'any(.capabilities[]; .name == $c)' <<<"$role" >/dev/null && continue
  cid=$(jq -er --arg c "$c" '.data.capabilities.edges[].node | select(.name == $c) | .id' <<<"$all")
  gql 'mutation($id: ID!, $c: ID) { roleEdit(id: $id) { relationAdd(input: {toId: $c, relationship_type: "has-capability"}) { id } } }' "$(v --arg id "$role_id" --arg c "$cid" '{id: $id, c: $c}')" >/dev/null
  echo "role: added $c"
done

group=$(gql 'query($s: String) { groups(search: $s, first: 50) { edges { node { id name roles { edges { node { id } } } allowed_marking { id } } } } }' "$(v --arg s "$group_name" '{s: $s}')" |
  jq -c --arg n "$group_name" '[.data.groups.edges[].node | select(.name == $n)][0] // empty')
if [ -z "$group" ] && [ -n "$official" ]; then
  echo "OpenCTI's built-in group '$group_name' is missing: not creating one (check Settings > Security > Groups)" >&2; exit 1
fi
if [ -z "$group" ]; then
  # Confidence 75: below the 100 of official imports, so a connector never overwrites their fields.
  id=$(gql 'mutation($i: GroupAddInput!) { groupAdd(input: $i) { id } }' "$(v --arg n "$group_name" '{i: {name: $n, description: "HEX703 connectors (deploy/connector-user.sh)", group_confidence_level: {max_confidence: 75, overrides: []}}}')" | jq -er .data.groupAdd.id)
  group=$(jq -nc --arg id "$id" '{id: $id, roles: {edges: []}, allowed_marking: []}')
  echo "created group '$group_name'"
fi
group_id=$(jq -r .id <<<"$group")
if ! jq -e --arg r "$role_id" 'any(.roles.edges[]; .node.id == $r)' <<<"$group" >/dev/null; then
  [ -z "$official" ] || { echo "group '$group_name' no longer has role '$role_name': not changing OpenCTI's own group" >&2; exit 1; }
  gql 'mutation($id: ID!, $r: ID) { groupEdit(id: $id) { relationAdd(input: {toId: $r, relationship_type: "has-role"}) { id } } }' "$(v --arg id "$group_id" --arg r "$role_id" '{id: $id, r: $r}')" >/dev/null
  echo "group: added role '$role_name'"
fi

markings=$(gql 'query { markingDefinitions(first: 500) { edges { node { id definition } } } }')
for mid in $(jq -r '.data.markingDefinitions.edges[].node.id' <<<"$markings"); do
  jq -e --arg m "$mid" 'any(.allowed_marking[]; .id == $m)' <<<"$group" >/dev/null && continue
  gql 'mutation($id: ID!, $m: ID) { groupEdit(id: $id) { relationAdd(input: {toId: $m, relationship_type: "accesses-to"}) { id } } }' "$(v --arg id "$group_id" --arg m "$mid" '{id: $id, m: $m}')" >/dev/null
  echo "group: may read marking $(jq -r --arg m "$mid" '.data.markingDefinitions.edges[].node | select(.id == $m) | .definition | .[0:40]' <<<"$markings")"
done

for l in "${labels[@]}"; do # labelAdd returns the existing label when it is there already
  gql 'mutation($v: String!) { labelAdd(input: {value: $v}) { id } }' "$(v --arg v "$l" '{v: $v}')" >/dev/null
  echo "label '$l' ready"
done

user=$(gql 'query($s: String) { users(search: $s, first: 50) { edges { node { id user_email user_confidence_level { max_confidence } groups { edges { node { id } } } } } } }' "$(v --arg s "$email" '{s: $s}')" |
  jq -c --arg e "$email" '[.data.users.edges[].node | select(.user_email == $e)][0] // empty')
if [ -z "$user" ]; then
  id=$(gql 'mutation($i: UserAddInput!) { userAdd(input: $i) { id } }' "$(v --arg n "connector-$name" --arg e "$email" --arg g "$group_id" --arg c "$confidence" '{i: ({name: $n, user_email: $e, user_service_account: true, prevent_default_groups: true, groups: [$g]} + (if $c == "" then {} else {user_confidence_level: {max_confidence: ($c | tonumber), overrides: []}} end))}')" | jq -er .data.userAdd.id)
  user=$(jq -nc --arg id "$id" --arg g "$group_id" --arg c "$confidence" '{id: $id, groups: {edges: [{node: {id: $g}}]}, user_confidence_level: (if $c == "" then null else {max_confidence: ($c | tonumber)} end)}')
  echo "created user $email"
fi
user_id=$(jq -r .id <<<"$user")
if ! jq -e --arg g "$group_id" 'any(.groups.edges[]; .node.id == $g)' <<<"$user" >/dev/null; then
  gql 'mutation($id: ID!, $g: ID) { userEdit(id: $id) { relationAdd(input: {toId: $g, relationship_type: "member-of"}) { id } } }' "$(v --arg id "$user_id" --arg g "$group_id" '{id: $id, g: $g}')" >/dev/null
  echo "user: added to '$group_name'"
fi

if [ -n "$confidence" ] && [ "$(jq -r '.user_confidence_level.max_confidence // empty' <<<"$user")" != "$confidence" ]; then
  gql 'mutation($id: ID!, $c: Any) { userEdit(id: $id) { fieldPatch(input: [{key: "user_confidence_level", value: [$c]}]) { id } } }' "$(v --arg id "$user_id" --arg c "$confidence" '{id: $id, c: {max_confidence: ($c | tonumber), overrides: []}}')" >/dev/null
  echo "user: confidence set to $confidence"
fi

token_ok() { # a usable token file: an env file needs exactly OPENCTI_TOKEN=<value>
  if [ -n "$official" ]; then grep -qx 'OPENCTI_TOKEN=[^[:space:]]\+' "$token_file" && ! grep -q '=CHANGE_ME' "$token_file"
  else ! grep -q '^CHANGE_ME' "$token_file"; fi
}
if [ -s "$token_file" ] && token_ok; then
  echo "kept    secrets/$(basename "$token_file")"
else
  umask 077
  rm -f "$token_file" # a placeholder or empty leftover keeps its mode on overwrite; start 600
  gql 'mutation($u: ID!, $i: UserTokenAddInput!) { userAdminTokenAdd(userId: $u, input: $i) { plaintext_token } }' "$(v --arg u "$user_id" --arg n "hex703 $name" '{u: $u, i: {name: $n, duration: "UNLIMITED"}}')" |
    jq -er --arg env "$official" '.data.userAdminTokenAdd.plaintext_token | if $env != "" then "OPENCTI_TOKEN=" + . else . end' >"$token_file"
  echo "created secrets/$(basename "$token_file")"
fi
