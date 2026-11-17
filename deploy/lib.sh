# Shared by deploy/*.sh (sourced, not run). Needs $deploy set to the deploy/ folder.

# Read KEY from .env the way compose does: last one wins; inline " # comment", surrounding
# whitespace and one pair of quotes are dropped. Prints $2 when KEY is unset or empty.
conf() {
  local v
  v=$(grep -E "^[[:space:]]*$1=" "$deploy/.env" | tail -1 | cut -d= -f2-) || true
  v=${v%%[[:space:]]#*}
  v=$(sed -E "s/^[[:space:]]+|[[:space:]]+\$//g; s/^\"(.*)\"\$/\\1/; s/^'(.*)'\$/\\1/" <<<"$v")
  echo "${v:-$2}"
}

# OpenCTI's API as the admin (APP__ADMIN__TOKEN in secrets/opencti.env). api_init sets $url and
# $token for gql, then waits until the API answers (after the nightly cold backup OpenCTI is
# still starting). Callers set -e and inherit_errexit, so a failed call stops the script.
api_init() {
  url="http://127.0.0.1:$(conf OPENCTI_PORT 8080)/graphql"
  token=$(grep '^APP__ADMIN__TOKEN=' "$deploy/secrets/opencti.env" | cut -d= -f2-)
  [[ -n $token && $token != CHANGE_ME* ]] || { echo "APP__ADMIN__TOKEN is missing or a placeholder" >&2; exit 1; }
  local wait_s=${HEX_API_WAIT:-300}
  until (gql '{ about { version } }') >/dev/null 2>&1; do # subshell: gql's exit only ends the probe
    wait_s=$((wait_s - 5))
    [ "$wait_s" -gt 0 ] || { echo "OpenCTI API did not answer at $url" >&2; exit 1; }
    sleep 5
  done
}

gql() { # gql <query> [variables-json]; the token goes through a file descriptor, never argv
  local out
  out=$(jq -n --arg q "$1" --argjson v "${2:-"{}"}" '{query: $q, variables: $v}' |
    curl -fsS -H @<(printf 'Authorization: Bearer %s\n' "$token") -H 'Content-Type: application/json' "$url" -d @-) ||
    { echo "OpenCTI API call failed ($url)" >&2; exit 1; }
  if jq -e '.errors' <<<"$out" >/dev/null 2>&1; then jq -r '.errors[].message' <<<"$out" >&2; exit 1; fi
  jq -e '.data' <<<"$out" >/dev/null 2>&1 || { echo "OpenCTI API returned no data" >&2; exit 1; }
  echo "$out"
}
