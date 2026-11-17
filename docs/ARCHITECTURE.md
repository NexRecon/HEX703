# Architecture — the map

## The idea in one picture

```text
             ┌──────────────────── HEX703 (private) ────────────────────┐
 Sources     │  our add-ons (Python 3.12 + pycti)        official OpenCTI │  Analysts
 LeakRadar ──┼─> connectors/leakradar ─┐                 (unmodified, CE) │
 RSS feeds ──┼─> connectors/rss ───────┤
 Telegram ───┼─> connectors/telegram ──┼──> OpenCTI API ──> OpenCTI ──────┼─> OpenCTI UI
 NVD/KEV/VT ─┼─> official connectors ──┘                     │           │
 OTX / MITRE │   (opencti/connector-* images, no code)       │ stream    │
             │                                               v           │
             │   services/alerting  <── OpenCTI live stream               ├─> Telegram / Slack / email
             │   services/reporting <── OpenCTI API                       ├─> PDF reports (EN / AR)
             └──────────────────────────────────────────────────────────┘
 OpenCTI's own dependencies: Elasticsearch, Redis, RabbitMQ, S3 object storage
```

- **OpenCTI** stores, links and shows all intelligence. We never change its code.
- **Official connectors** come first: if OpenCTI ships a connector for a source
  (CVE, CISA KEV, AlienVault OTX, MITRE ATT&CK, …) we run its image and write no code.
- **Our connectors** exist only for sources with no official connector (LeakRadar, Telegram,
  our RSS choices). They turn source records into STIX 2.1 and send them through `pycti`.
- **Our services** read from OpenCTI (API or live stream) and act: alerts, reports.
- **The watchlist** (company assets and any term to watch) and the alert rules are
  labelled objects in OpenCTI itself (D9); connectors and services read them via the API.
- **Scoring against the watchlist** happens in our connectors before data reaches
  OpenCTI, so OpenCTI holds the score as a normal field (confidence, labels, score).

## Repository layout and lanes

Each top-level folder is a **lane**. One PR stays in one lane (plus its tests). A PR may also
add or change its own texts in `locales/en.json` and `locales/ar.json` (AGENTS.md puts every
user-facing string there); that stays within its lane.

| Folder | Lane | What lives here |
|---|---|---|
| `deploy/` | deploy | Docker Compose for the whole stack, `.env.example`, pinned versions |
| `connectors/<name>/` | connector-<name> | One folder per custom connector: `src/`, `tests/`, `Dockerfile`, `README.md` |
| `services/<name>/` | service-<name> | Long-running add-ons that are not connectors (alerting, reporting) |
| `libs/hex_common/` | libs | Shared Python: settings, `t()` translations, redaction, logging |
| `locales/` | locales | `en.json`, `ar.json` — every user-facing string |
| `compat/` | compat | The list of OpenCTI API types/fields we use + the release checker |
| `docs/` | docs | This map, decisions, runbooks |
| `.github/` | ci | Workflows, templates |

Folders appear when their first roadmap issue creates them, not before.

## Environments

| | dev | prod |
|---|---|---|
| Where | developer laptop (Ubuntu 26.04, 14 GB RAM) | office PC (Ubuntu 26.04, 64 GB RAM, 2 TB) |
| OpenCTI | same pinned release as prod, lean profile (small Elasticsearch heap, one worker) | pinned release, full sizing |
| Data | real sources with dry-run / low limits (e.g. LeakRadar never spends points) | real sources, full limits |
| Access | local machine only | local machine first, office LAN next, VPN later |
| Difference | values in `.env` only — same compose file | |

## Upgrades

OpenCTI ships weekly releases and a licensed LTS line; we run Community Edition, so we
pin an exact weekly release (D12). CI runs our `compat/` check against the pinned
release **and** the newest one, so a breaking change is visible before we upgrade.
We upgrade on purpose, never automatically. Upgrading = changing one version in `.env`.
