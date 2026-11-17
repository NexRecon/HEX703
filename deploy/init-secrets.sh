#!/usr/bin/env bash
# Create deploy/secrets/ with one env file per service (D11). Internal credentials are
# generated here and shared where two services must agree; existing files are never
# overwritten. Values are never printed.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
mkdir -p secrets
chmod 700 secrets

rand() { openssl rand -hex 24; }
uuid() { cat /proc/sys/kernel/random/uuid; }

# write <file> <content>: only if the file does not exist yet
write() {
  if [ -e "secrets/$1" ]; then
    echo "kept    secrets/$1"
  else
    printf '%s\n' "$2" > "secrets/$1"
    echo "created secrets/$1"
  fi
}

# The core files share generated values: create all four or none, never a mix.
core=(opencti.env worker.env minio.env rabbitmq.env)
present=0
for f in "${core[@]}"; do [ -e "secrets/$f" ] && present=$((present + 1)); done
if [ "$present" -gt 0 ] && [ "$present" -lt "${#core[@]}" ]; then
  echo "secrets/ has only $present of ${core[*]}; shared values would disagree. Fix by hand (docs/SECRETS.md)." >&2
  exit 1
fi

admin_token=$(uuid) minio_user=hex703-minio minio_pass=$(rand) rabbit_user=hex703-rabbit rabbit_pass=$(rand)

write opencti.env "APP__ADMIN__PASSWORD=$(rand)
APP__ADMIN__TOKEN=$admin_token
APP__ENCRYPTION_KEY=$(openssl rand -base64 32)
APP__HEALTH_ACCESS_KEY=$(uuid)
MINIO__ACCESS_KEY=$minio_user
MINIO__SECRET_KEY=$minio_pass
RABBITMQ__USERNAME=$rabbit_user
RABBITMQ__PASSWORD=$rabbit_pass"
write worker.env "OPENCTI_TOKEN=$admin_token"
write minio.env "MINIO_ROOT_USER=$minio_user
MINIO_ROOT_PASSWORD=$minio_pass"
write rabbitmq.env "RABBITMQ_DEFAULT_USER=$rabbit_user
RABBITMQ_DEFAULT_PASS=$rabbit_pass"
# Our own connectors read the admin token as a raw file (OPENCTI_TOKEN_FILE, D11). Taken from
# worker.env, so installs made before this file existed get it on the next run too.
write opencti_token "$(sed -n 's/^OPENCTI_TOKEN=//p' secrets/worker.env)"
