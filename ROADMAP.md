# Roadmap

Milestones in order. Each line is one or more GitHub issues on the **HEX703** board, where the
live status is. The marks show the state on 2026-11-30: [x] done, [~] partly, [ ] open. A milestone is done when all its issues are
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

The stack runs on the prod PC and on dev laptops; the UI listens on the local machine only
until TLS (#20).

## M0 — Foundations
- [x] Python project layout with `uv`: `libs/hex_common/`, lint (`ruff`), tests (`pytest`)
- [x] CI: lint + tests + Arabic-script guard + secret scan on every PR and on `main`
- [x] `libs/hex_common`: settings from env, secrets from files (D11), `t()` with `locales/en.json` / `ar.json`

## M1 — OpenCTI core stack on Ubuntu
- [x] `deploy/docker-compose.yml`: OpenCTI (pinned release, D12), worker, Elasticsearch, Redis, RabbitMQ,
  S3 storage — every image pinned, loopback-only ports, healthchecks
- [x] `deploy/.env.example` with dev (14 GB laptop, lean) and prod (64 GB PC) sizing;
  secret files listed in `docs/SECRETS.md`
- [x] Runs healthy on the dev laptop and the prod PC (#48)
- [~] Backup and restore, on by default to a local folder; open: #191 (safe, complete), #197 (encrypted, second copy)
- [x] Disk retention: automatic cleanup with per-category switches

## M2 — LeakRadar connector + watchlist
- [x] Watchlist and alert rules as labelled OpenCTI objects, read by `hex_common` (D9)
- [x] LeakRadar client (free reads only; it cannot spend points)
- [~] Opt-in point spending in Settings > Leaked logins: off by default, daily cap, ledger (#178, D13); open: #187
- [x] Map records to STIX 2.1 (identity, indicators, observables, report) with stable ids
- [x] Dark web: monitors, posts as Reports, Enrichment button, Search tab (#139 to #176)
- [ ] Score against the watchlist (#12)
- [~] What is stored: as found, marked TLP:AMBER, never in logs or alerts (D13, #203)
- [x] Dedup across runs; dry-run mode for dev

## M3 — Upgrade guard
- [x] `compat/`: list of OpenCTI GraphQL types/fields we use + checker script
- [x] CI job: run the checker against our pinned OpenCTI release and the newest one

## M4 — Official feeds + CVE view
- [x] Official connectors: MITRE ATT&CK, CVE (NVD), CISA KEV, AlienVault OTX, VirusTotal, EPSS — pinned images, keys as secret files
- [~] Start them one at a time with limits (avoid the queue overload seen 2026-11-01) (#14)
- [x] RSS through OpenCTI's own ingestion, with links added by `connectors/report-links`
- [x] Ransomware leak-site source from an existing tracker (official connector first)
- [x] CVE view in OpenCTI: ranking, country lens, exploit and defence references

## M5 — Telegram collector
- [x] `connectors/telegram`: dedicated account, analyst-listed groups, text only, link back (D10)
- [ ] Full history of a chat on request (#180)

## M6 — Alerting
- [x] `services/alerting`: read the OpenCTI live stream, alert by the rules kept in OpenCTI
- [ ] CVE notification rules: KEV, high EPSS, watchlist product (#31)
- [~] Delivery: Telegram works, texts from `locales/` (EN default, AR by setting); Slack and email open (#106)
- [ ] No lost alerts, no floods (#190)

## M7 — Reporting
- [x] `services/reporting`: HEX703-branded PDF reports from OpenCTI data, open fonts covering Arabic
- [x] English and Arabic (RTL) output
- [ ] Real markings in PDFs (#194), several results in one PDF (#182), blank PDF of a Report (#181)

## M8 — Beta
- [ ] TLS reverse proxy, secret rotation (#20)
- [~] Monitoring of the stack (#21); open: real Health views and liveness (#185)
- [x] Settings application: watchlist, Health, Setup, Guide, Search, Leaked logins, Upgrade
- [x] Upgrade inventory and one-click update (#165, #170, #172); open: #192
- [ ] Review findings of 2026-11-30, in order H, M, L: index #210
- [ ] Security for release: audit log (#193), roles (#195), store network (#196), hardening (#206)
- [ ] Interface: professional design (#186), live status (#184), guides (#202)
- [ ] Licence and provider terms (#207)

## Later (after beta, not scheduled)
- Own dark-web crawler — only after a security review (D10)
- Telegram file download — a switch, off by default, after a security review (D10)
- Real-time attack telemetry: GreyNoise, Shadowserver
- Remote access over Tailscale or WireGuard (#36, after #20)
- Custom platform name and logo through OpenCTI's own settings (#208)
- Retention control per source in Settings (#204)
- Team on-boarding: CODEOWNERS, branch protection (#22, now priority H)
