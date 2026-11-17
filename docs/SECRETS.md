# Secrets

Every secret lives in a gitignored file under `deploy/secrets/` (directory `700`, files
`600`). Nothing secret goes in `deploy/.env`, in git, in chat, in issues or in PRs (D11,
AGENTS.md rule 4). A value starting with `CHANGE_ME` is a placeholder: the stack's
`secrets-check` service refuses to start while a core file (`*.env`) holds one, and each
connector refuses to start while its own key file does (`hex_common.settings`).
The check runs on `docker compose up`; containers that Docker restarts on its own
(`restart: always`, a reboot) or `up --no-deps` skip it, so fill placeholders before the first `up`.

## Create them

```bash
deploy/init-secrets.sh   # generates internal credentials; never overwrites existing files
```

## The files

OpenCTI's images read settings only from environment variables (no `*_FILE` support), so
the core stack uses one env file per service. Values two services share are generated
once and written to both.

| File | Used by | Holds | Where it comes from |
|---|---|---|---|
| `opencti.env` | `opencti` | admin password, admin token, encryption key, health key, MinIO and RabbitMQ credentials | generated |
| `worker.env` | `worker`, official connectors | `OPENCTI_TOKEN` (= admin token) | generated |
| `minio.env` | `minio` | root user and password | generated |
| `rabbitmq.env` | `rabbitmq` | default user and password | generated |
| `opencti_token` | our own connectors (`OPENCTI_TOKEN_FILE`) | the admin token from `worker.env`, the raw value only | generated (copied from `worker.env`; a re-run adds it to older installs) |
| `leakradar_token` | `connectors/leakradar` (`LEAKRADAR_TOKEN_FILE`) | LeakRadar API key, the raw value only | by hand, from the LeakRadar account |
| `cve.env`, `otx.env`, `virustotal.env` | official connectors (`docs/connectors.md`) | `CVE_API_KEY`, `ALIENVAULT_API_KEY`, `VIRUSTOTAL_TOKEN` | by hand, when the connector is turned on; no placeholder |
| `telegram_api_hash` | `connectors/telegram` (`TELEGRAM_API_HASH_FILE`) | API hash of the company Telegram account, the raw value only | by hand, from my.telegram.org (connectors/telegram/README.md) |
| `telegram_session` | `connectors/telegram` (`TELEGRAM_SESSION_FILE`) | login session of that account; whoever holds it is the account | written by the connector's login step, never by hand |
| `telegram_alert_token` | `deploy/alert.sh` | Telegram bot token for failure alerts, the raw value only | by hand, from @BotFather (docs/runbook.md, Alerts) |

Our own connectors and services read one raw value per file through `<NAME>_FILE`
(`hex_common.settings.secret`). External keys for our own code are added here by the issue that first needs them.
Exception to D11's placeholders: the official connectors' key files (`cve.env`, `otx.env`,
`virustotal.env`) are created only when the connector is turned on, with the real value. Those
images do not refuse a placeholder, and a placeholder in any `*.env` would stop the whole stack.

## Log in

The admin login is `OPENCTI_ADMIN_EMAIL` from `deploy/.env`; the password is
`APP__ADMIN__PASSWORD` in `deploy/secrets/opencti.env`. Read it on the machine:
`grep APP__ADMIN__PASSWORD deploy/secrets/opencti.env`.

## Rotate one

Edit the value in every file that holds it (the table above), then
`sudo docker compose -f deploy/docker-compose.yml up -d` to recreate the affected containers.
Do not change `APP__ENCRYPTION_KEY` after first start: OpenCTI uses it for stored data.
