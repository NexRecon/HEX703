#!/usr/bin/env bash
# The data stores sit on an internal network that only OpenCTI and the monitor join (#196):
# checked on the compose model as compose resolves it (every profile), with the example
# settings and stand-in secret files. Needs docker compose; run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cp -r "$here" "$t/deploy"
cp "$here/.env.example" "$t/deploy/.env"
mkdir -p "$t/deploy/secrets"
for f in $(grep -oE 'secrets/[a-z0-9_.-]+' "$here/docker-compose.yml" | sort -u); do : >>"$t/deploy/$f"; done
model=$(docker compose -f "$t/deploy/docker-compose.yml" --profile '*' config --format json)

stores=(elasticsearch redis minio)
allowed=" opencti monitor ${stores[*]} "
for s in "${stores[@]}"; do
  nets=$(jq -c --arg s "$s" '.services[$s].networks | keys' <<<"$model")
  [ "$nets" = '["stores"]' ] || fail "$s is on $nets, not only on stores"
  jq -e --arg s "$s" '.services[$s].ports // [] | length == 0' <<<"$model" >/dev/null || fail "$s publishes a port"
done
jq -e '.networks.stores.internal == true' <<<"$model" >/dev/null || fail "the stores network is not internal"
while read -r svc; do
  [[ $allowed == *" $svc "* ]] || fail "$svc joins the stores network"
done < <(jq -r '.services | to_entries[] | select(.value.networks | has("stores")) | .key' <<<"$model")
for s in connector-leakradar settings alerting worker; do
  jq -e --arg s "$s" '.services[$s].networks | has("stores") | not' <<<"$model" >/dev/null || fail "$s can reach the stores"
done
echo "networks: ok"
