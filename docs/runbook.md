# Runbook — run the stack

Bash, from the repo root, Ubuntu. Every command below was run on the dev laptop on
2026-11-15 from a fresh clone of `main` (OpenCTI `7.261109.0`): healthy in about a minute.
The prod PC follows the same steps when the owner gives access; only `deploy/.env` sizing differs.

## Once per machine

```bash
sudo apt install -y docker.io docker-compose-v2   # Ubuntu packages; use Docker with sudo
sysctl vm.max_map_count                           # Elasticsearch needs >= 262144
# if lower: echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/99-elasticsearch.conf && sudo sysctl --system
```

Docker runs with `sudo`; do not add your user to the `docker` group (it is root-equivalent).
Free RAM before starting on the 14 GB laptop: the lean profile needs about 5 GB.

## First start

```bash
cp deploy/.env.example deploy/.env   # non-secret settings; on prod set the prod sizing column
deploy/init-secrets.sh               # generates deploy/secrets/ (docs/SECRETS.md)
sudo docker compose -f deploy/docker-compose.yml up -d --wait --wait-timeout 600
sudo docker compose -f deploy/docker-compose.yml ps -a
```

Expected: `elasticsearch`, `minio`, `opencti`, `rabbitmq`, `redis` are `(healthy)`, `worker`
is `Up`, and `secrets-check` is `Exited (0)`. `Exited (1)` from `secrets-check` means a
secret file still holds a `CHANGE_ME` placeholder; it prints which file.

## Log in

Open <http://localhost:8080> on the same machine (the UI listens on 127.0.0.1 only).
Email: `OPENCTI_ADMIN_EMAIL` in `deploy/.env`. Password:

```bash
grep APP__ADMIN__PASSWORD deploy/secrets/opencti.env
```

## Daily use

```bash
sudo docker compose -f deploy/docker-compose.yml stop           # stop, keep all data
sudo docker compose -f deploy/docker-compose.yml up -d --wait   # start again
sudo docker compose -f deploy/docker-compose.yml logs -f --tail 100 opencti worker
```

## Upgrade OpenCTI (D12)

Only after the compat check passes against the new release (M3) and a backup exists (#7):

```bash
sed -i 's/^OPENCTI_VERSION=.*/OPENCTI_VERSION=<new release>/' deploy/.env
sudo docker compose -f deploy/docker-compose.yml pull opencti worker
sudo docker compose -f deploy/docker-compose.yml up -d --wait --wait-timeout 600
```

## Known

- `-lts` image tags need a paid license (`LTS_REQUIRED_ACTIVATION`); use regular releases (D12).
- `sudo docker compose ... down -v` deletes all OpenCTI data. Do not use it on a stack you keep.
