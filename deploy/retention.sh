#!/usr/bin/env bash
# Disk retention (docs/runbook.md, Retention). OpenCTI's own retention rules do the deleting;
# this script keeps the rules named "hex703 <scope>" in line with the RETENTION_* switches in
# .env and prunes Docker temp files. Objects labelled hex-keep or hex-watch are never deleted.
# usage: sudo deploy/retention.sh [--plan | --dry-run]
#   --plan     print what the switches ask for (no API, no changes)
#   --dry-run  also ask OpenCTI how many objects each rule would delete (no changes)
#   (none)     apply: create/replace/remove the rules, prune Docker temp files
set -euo pipefail
shopt -s inherit_errexit # a failed API call inside $(...) must stop the script, never yield ""
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"

case ${1:-} in
  --plan) mode=plan ;; --dry-run) mode=dry ;; "") mode=apply ;;
  *) echo "usage: $0 [--plan | --dry-run]" >&2; exit 2 ;;
esac

days() {
  local v; v=$(conf "$1" "$2")
  [[ $v =~ ^[0-9]+$ ]] || { echo "$1 must be a whole number of days (0 = off), got '$v'" >&2; exit 1; }
  echo "$v"
}
# Plain assignments, so a bad value stops the script (set -e ignores failures inside declare).
data=$(days RETENTION_DATA_DAYS 0)
files=$(days RETENTION_FILES_DAYS 0)
temp=$(days RETENTION_TEMP_DAYS 7)
history=$(days RETENTION_HISTORY_DAYS 0)
declare -A want=([knowledge]=$data [file]=$files [workbench]=$temp [history]=$history)
scopes=(knowledge file workbench history)
keep=(hex-keep hex-watch)
types=$(conf RETENTION_DATA_TYPES "")
if [ "${want[knowledge]}" -gt 0 ]; then
  [ -n "$types" ] || { echo "RETENTION_DATA_DAYS is set: list the types to expire in RETENTION_DATA_TYPES" >&2; exit 1; }
  IFS=, read -ra list <<<"$types,"
  for ty in "${list[@]}"; do
    [[ $ty =~ ^[[:space:]]*[A-Za-z][A-Za-z-]*[[:space:]]*$ ]] ||
      { echo "RETENTION_DATA_TYPES has an empty or invalid entry: '$types'" >&2; exit 1; }
  done
fi

for s in "${scopes[@]}"; do
  if [ "${want[$s]}" -eq 0 ]; then echo "$s: off"; continue; fi
  extra=""; [ "$s" = knowledge ] && extra=" types=$types keep=$(IFS=,; echo "${keep[*]}")"
  echo "$s: older than ${want[$s]} days$extra"
done
if [ "$temp" -eq 0 ]; then echo "docker-temp: off"; else echo "docker-temp: unused images and build cache older than $temp days"; fi
[ "$mode" = plan ] && exit 0

url="http://127.0.0.1:$(conf OPENCTI_PORT 8080)/graphql"
token=$(grep '^APP__ADMIN__TOKEN=' "$deploy/secrets/opencti.env" | cut -d= -f2-)
[[ -n $token && $token != CHANGE_ME* ]] || { echo "APP__ADMIN__TOKEN is missing or a placeholder" >&2; exit 1; }
gql() { # gql <query> [variables-json]; the token goes through a file descriptor, never argv
  local out
  out=$(jq -n --arg q "$1" --argjson v "${2:-"{}"}" '{query: $q, variables: $v}' |
    curl -fsS -H @<(printf 'Authorization: Bearer %s\n' "$token") -H 'Content-Type: application/json' "$url" -d @-) ||
    { echo "OpenCTI API call failed ($url)" >&2; exit 1; }
  jq -e '.data' <<<"$out" >/dev/null 2>&1 || { echo "OpenCTI API returned no data" >&2; exit 1; }
  if jq -e '.errors' <<<"$out" >/dev/null; then jq -r '.errors[].message' <<<"$out" >&2; exit 1; fi
  echo "$out"
}

# After the nightly cold backup OpenCTI is still starting: wait until the API answers.
wait_s=${HEX_API_WAIT:-300}
until (gql '{ about { version } }') >/dev/null 2>&1; do # subshell: gql's exit only ends the probe
  wait_s=$((wait_s - 5))
  [ "$wait_s" -gt 0 ] || { echo "OpenCTI API did not answer at $url" >&2; exit 1; }
  sleep 5
done

# Label ids for the keep filter. Apply creates the labels so the filter holds from day one;
# dry-run only looks them up (a label that does not exist yet is on nothing).
keep_ids=()
for l in "${keep[@]}"; do
  if [ "$mode" = apply ]; then
    id=$(gql 'mutation($v: String!) { labelAdd(input: {value: $v}) { id } }' "$(jq -n --arg v "$l" '{v: $v}')" | jq -er .data.labelAdd.id)
  else
    id=$(gql 'query($v: String) { labels(search: $v, first: 50) { edges { node { id value } } } }' "$(jq -n --arg v "$l" '{v: $v}')" |
      jq -r --arg v "$l" '[.data.labels.edges[].node | select(.value == $v) | .id][0] // empty')
  fi
  [ -n "$id" ] && keep_ids+=("$id")
done
# Fail closed: never store a knowledge rule without the full keep-list.
if [ "$mode" = apply ] && [ "${#keep_ids[@]}" -ne "${#keep[@]}" ]; then
  echo "could not resolve every keep label (${keep[*]}); no rule changed" >&2; exit 1
fi

filters() { # filter group JSON for a scope
  if [ "$1" != knowledge ]; then echo ""; return; fi
  jq -cn --arg types "$types" --args '{
    mode: "and", filterGroups: [],
    filters: ([{key: ["entity_type"], values: ($types | split(",") | map(gsub("^ +| +$"; ""))), operator: "eq", mode: "or"}]
      + (if ($ARGS.positional | length) > 0
         then [{key: ["objectLabel"], values: $ARGS.positional, operator: "not_eq", mode: "and"}] else [] end))
  }' "${keep_ids[@]}"
}
input() { # plain assignment first: a failed filters() must stop here, never store filters ""
  local f
  f=$(filters "$1")
  if [ "$1" = knowledge ] && [ -z "$f" ]; then echo "empty knowledge filter; no rule changed" >&2; exit 1; fi
  jq -cn --arg s "$1" --argjson d "${want[$1]}" --arg f "$f" \
    '{name: ("hex703 " + $s), scope: $s, max_retention: $d, retention_unit: "days", filters: $f}'
}
existing() { gql 'query { retentionRules(search: "hex703", first: 50) { edges { node { id name } } } }' |
  jq -r --arg n "hex703 $1" '.data.retentionRules.edges[].node | select(.name == $n) | .id'; }

for s in "${scopes[@]}"; do
  if [ "$mode" = dry ]; then
    [ "${want[$s]}" -eq 0 ] && continue
    n=$(gql 'mutation($i: RetentionRuleAddInput) { retentionRuleCheck(input: $i) }' "{\"i\": $(input "$s")}" | jq -r .data.retentionRuleCheck)
    echo "$s: would delete $n now"
    continue
  fi
  ids=$(existing "$s") # a failed lookup stops here instead of leaving an old rule active
  for id in $ids; do
    gql 'mutation($id: ID!) { retentionRuleEdit(id: $id) { delete } }' "$(jq -n --arg id "$id" '{id: $id}')" >/dev/null
  done
  if [ "${want[$s]}" -gt 0 ]; then
    gql 'mutation($i: RetentionRuleAddInput!) { retentionRuleAdd(input: $i) { id } }' "{\"i\": $(input "$s")}" >/dev/null
    echo "$s: rule set (OpenCTI's retention manager applies it)"
  else
    echo "$s: no rule"
  fi
done

if [ "$temp" -gt 0 ]; then
  if [ "$mode" = dry ]; then
    echo "docker-temp: $(docker images -qf dangling=true | wc -l) unused images now"
  else
    docker image prune -f --filter "until=$((temp * 24))h" | tail -1
    docker builder prune -f --filter "until=$((temp * 24))h" | tail -1
  fi
fi
