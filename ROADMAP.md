# Roadmap

Milestones in order. Each line is one GitHub issue on the **HEX703** board
(status lives on the board, not here). A milestone is done when all its issues are
**Done** or **Skipped** with a reason.

## What beta means

The first release with live features on real data, stable for weeks, easy to use.
You and the analysts can:

- keep a flexible **watchlist** (names, domains, emails, tools, products, any term) in
  OpenCTI and set what raises an alert — no deploy (D9);
- see watchlist matches from leaks (LeakRadar), ransomware leak sites, feeds and
  Telegram groups, with a link back to the source;
- get a **Telegram alert within minutes** when a rule matches;
- answer "what do we patch or defend first" in a **CVE view**: ranked known-exploited >
  EPSS > CVSS > date, by country, with exploit and defence references; notifications
  only for KEV, high-EPSS or watchlist CVEs;
- enrich with **VirusTotal** and export **HEX703 PDF reports** in English and Arabic.

Until the owner says otherwise, everything is built and run on the dev laptop; the
UI listens on the local machine only.

## M0 — Foundations
- Python project layout with `uv`: `libs/hex_common/`, lint (`ruff`), tests (`pytest`)
- CI: lint + tests + Arabic-script guard + secret scan on every PR and on `main`
- `libs/hex_common`: settings from env, secrets from files (D11), `t()` with `locales/en.json` / `ar.json`

## M1 — OpenCTI core stack on Ubuntu
- `deploy/docker-compose.yml`: OpenCTI (pinned release, D12), worker, Elasticsearch, Redis, RabbitMQ,
  S3 storage — every image pinned, loopback-only ports, healthchecks
- `deploy/.env.example` with dev (14 GB laptop, lean) and prod (64 GB PC) sizing;
  secret files listed in `docs/SECRETS.md`
- Runs healthy on the dev laptop (prod PC when the owner grants access)
- Backup and restore, on by default to a local folder, tested end to end
- Disk retention: automatic cleanup with per-category switches

## M2 — LeakRadar connector + watchlist
- Watchlist and alert rules as labelled OpenCTI objects, read by `hex_common` (D9)
- Port the LeakRadar client from `hex-platform` (free pull only; it cannot spend points)
- Opt-in point spending: off by default, per-record approval in OpenCTI, daily cap, no double buy (D13)
- Map records to STIX 2.1 (identity, indicators, observables, report) with stable ids
- Score against the watchlist; redact secrets before anything is stored or logged
- Dedup across runs; dry-run mode for dev

## M3 — Upgrade guard
- `compat/`: list of OpenCTI GraphQL types/fields we use + checker script
- CI job: run the checker against our pinned OpenCTI release and the newest one

## M4 — Official feeds + CVE view
- Official connectors: MITRE ATT&CK, CVE (NVD), CISA KEV, AlienVault OTX, VirusTotal, EPSS — pinned images, keys as secret files
- Start them one at a time with limits (avoid the queue overload seen 2026-11-01)
- RSS: use an official connector if one fits, otherwise `connectors/rss`
- Ransomware leak-site source from an existing tracker (official connector first)
- CVE view in OpenCTI: ranking, country lens, exploit and defence references

## M5 — Telegram collector
- `connectors/telegram`: dedicated account, analyst-listed groups, text only, link back (D10)

## M6 — Alerting
- `services/alerting`: read the OpenCTI live stream, alert by the rules kept in OpenCTI
- CVE notification rules: KEV, high EPSS, watchlist product
- Delivery: Telegram, Slack, email; texts from `locales/` (EN default, AR by setting)

## M7 — Reporting
- `services/reporting`: HEX703-branded PDF reports from OpenCTI data, open fonts covering Arabic
- English and Arabic (RTL) output

## M8 — Beta
- TLS reverse proxy, secret rotation, resource limits tuned on the prod PC
- Monitoring of the stack (health, queues, disk) — decide if Wazuh comes back

## Later (after beta, not scheduled)
- Own dark-web crawler — only after a security review (D10)
- Telegram file download — a switch, off by default, after a security review (D10)
- Dedicated settings page — only if editing the watchlist in OpenCTI proves too hard
- Real-time attack telemetry: GreyNoise, Shadowserver
- Remote access over Tailscale or WireGuard
- Team on-boarding: CODEOWNERS, branch protection, first teammates' issues
