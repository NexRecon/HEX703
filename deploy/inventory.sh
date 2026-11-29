#!/usr/bin/env bash
# What we set up inside OpenCTI, before and after an upgrade (docs/runbook.md, Upgrade OpenCTI;
# hex_common.inventory, #165). Runs as the admin inside the settings image, so nothing is
# installed on the host. compare exits 1 when something was removed or a count shrank.
# usage: sudo deploy/inventory.sh save <file> | compare <file>
set -euo pipefail
shopt -s inherit_errexit
deploy=$(cd "${HEX_DEPLOY_DIR:-$(dirname "$0")}" && pwd -P)
# shellcheck source=deploy/lib.sh
. "$(dirname "$0")/lib.sh"
usage() { echo "usage: sudo deploy/inventory.sh save <file> | compare <file>" >&2; exit 2; }
[ $# -eq 2 ] || usage
cmd=$1 file=$2
case $cmd in save | compare) ;; *) usage ;; esac
[ "$cmd" = save ] || [ -r "$file" ] || { echo "no saved inventory at $file" >&2; exit 2; }

token=$(grep '^APP__ADMIN__TOKEN=' "$deploy/secrets/opencti.env" | cut -d= -f2-) || true
[[ -n $token && $token != CHANGE_ME* ]] || { echo "APP__ADMIN__TOKEN is missing or a placeholder" >&2; exit 2; }
tok=$(mktemp)
trap 'rm -f "$tok" "$file.partial"' EXIT
chmod 600 "$tok"
printf '%s' "$token" >"$tok"
chown "$(conf HEX_UID 1000)" "$tok" # the settings image runs as the deploy user (#87)

run=(docker compose --progress quiet -f "$deploy/docker-compose.yml" run --rm --no-deps -T
  -v "$tok:/run/admin_token:ro" -e OPENCTI_TOKEN_FILE=/run/admin_token
  --entrypoint python settings -m hex_common.inventory "$cmd" -)
if [ "$cmd" = save ]; then
  (umask 077 && "${run[@]}" >"$file.partial") # it lists user e-mails: keep it private
  mv "$file.partial" "$file"
  echo "saved $file"
else
  "${run[@]}" <"$file"
fi
