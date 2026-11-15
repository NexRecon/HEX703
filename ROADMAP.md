# Roadmap

Milestones in order. Each line is one GitHub issue on the **HEX703** board
(status lives on the board, not here). A milestone is done when all its issues are
**Done** or **Skipped** with a reason.

## M0 — Foundations
- Python project layout with `uv`: `libs/hex_common/`, lint (`ruff`), tests (`pytest`)
- CI: lint + tests + Arabic-script guard + secret scan on every PR and on `main`
- `libs/hex_common`: settings from env, `t()` with `locales/en.json` / `ar.json`

## M1 — OpenCTI core stack on Ubuntu
- `deploy/docker-compose.yml`: OpenCTI LTS, worker, Elasticsearch, Redis, RabbitMQ,
  S3 storage — every image pinned, loopback-only ports, healthchecks
- `deploy/.env.example` with dev and prod sizing (laptop vs 32 GB PC)
- Runs healthy on the dev laptop and on the prod PC (documented commands, verified)
- Backup and restore of OpenCTI data, tested once end to end

## M2 — Upgrade guard
- `compat/`: list of OpenCTI GraphQL types/fields we use + checker script
- CI job: run the checker against the current LTS and the newest OpenCTI release

## M3 — First source: LeakRadar connector
- Port the LeakRadar client from `hex-platform` (free pull only; spending points is impossible by design)
- Map records to STIX 2.1 (identity, indicators, observables, report) with stable ids
- Score against company assets; redact secrets before anything is stored or logged
- Dedup across runs; dry-run mode for dev

## M4 — Feeds through official connectors
- Enable official connectors: MITRE ATT&CK, CVE (NVD), CISA KEV, AlienVault OTX — pinned images, keys in `.env`
- Start them one at a time with limits (avoid the queue overload seen 2026-11-01)
- RSS: use an official connector if one fits, otherwise `connectors/rss`

## M5 — Alerting
- `services/alerting`: read the OpenCTI live stream, raise alerts on asset matches and high scores
- Delivery: Telegram, Slack, email; texts from `locales/` (EN default, AR by setting)

## M6 — Reporting
- `services/reporting`: PDF reports from OpenCTI data, open fonts covering Arabic
- English and Arabic (RTL) output

## M7 — Beta
- TLS reverse proxy, secret rotation, resource limits tuned on the prod PC
- Monitoring of the stack (health, queues, disk) — decide if Wazuh comes back
- Team on-boarding: CODEOWNERS, branch protection, first teammates' issues
