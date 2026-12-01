# Architecture — the map

## The idea in one picture

```text
             ┌──────────────────── HEX703 (private) ────────────────────┐
 Sources     │  our add-ons (Python 3.12 + pycti)        official OpenCTI │  Analysts
 LeakRadar ──┼─> connectors/leakradar ─┐                 (unmodified, CE) │
 RSS feeds ──┼─> (OpenCTI's own RSS) ──┤
 Telegram ───┼─> connectors/telegram ──┼──> OpenCTI API ──> OpenCTI ──────┼─> OpenCTI UI
 NVD/KEV/VT ─┼─> official connectors ──┘                     │           │
 OTX / MITRE │   (opencti/connector-* images, no code)       │ stream    │
             │                                               v           │
             │   services/alerting  <── OpenCTI live stream               ├─> Telegram
             │   services/reporting <── OpenCTI API                       ├─> PDF reports (EN / AR)
             └──────────────────────────────────────────────────────────┘
 OpenCTI's own dependencies: Elasticsearch, Redis, RabbitMQ, S3 object storage
```

- **OpenCTI** stores, links and shows all intelligence. We never change its code. Its data stores
  (Elasticsearch, Redis, MinIO) sit on an internal `stores` network that only OpenCTI and the
  stack monitor join; connectors, workers and our services reach OpenCTI's API and RabbitMQ only
  (#196, checked by `deploy/test-networks.sh`).
- **Official connectors** come first: if OpenCTI ships a connector for a source
  (CVE, CISA KEV, AlienVault OTX, MITRE ATT&CK, …) we run its image and write no code.
- **Our connectors** exist only for sources with no official connector (LeakRadar, Telegram)
  or to add what an official one lacks (nvd-kev, report-links). They turn source records into STIX 2.1 and send them through `pycti`.
- **Our services** read from OpenCTI (API or live stream) and act: alerts, reports. `settings` is
  the admin and analyst web application: watchlist, health, setup, dark web search, leaked logins,
  updates. It acts in OpenCTI as the signed-in user.
- **The watchlist** (company assets and any term to watch) and the alert rules are
  labelled objects in OpenCTI itself (D9); connectors and services read them via the API.
- **Scoring against the watchlist** is not built yet (#12). It will happen in our connectors, so
  OpenCTI holds the score as a normal field.

## Repository layout and lanes

Each top-level folder is a **lane**. One PR stays in one lane (plus its tests). A PR may also
add or change its own texts in `locales/en.json` and `locales/ar.json` (AGENTS.md puts every
user-facing string there); that stays within its lane.

| Folder | Lane | What lives here |
|---|---|---|
| `deploy/` | deploy | Docker Compose for the whole stack, `.env.example`, pinned versions |
| `connectors/<name>/` | connector-<name> | One folder per custom connector: `src/`, `tests/`, `Dockerfile`, `README.md` |
| `services/<name>/` | service-<name> | Long-running add-ons that are not connectors (alerting, reporting, settings) |
| `libs/hex_common/` | libs | Shared Python: settings, `t()` translations, watchlist, text matching, countries, upgrade inventory, bundle import that reports what OpenCTI rejected (#189), heartbeat of polling add-ons (#242) |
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
| Data | real sources with low limits (e.g. LeakRadar never spends points) | real sources, full limits |
| Access | local machine only | local machine only until TLS (#20) |
| Difference | values in `.env` only — same compose file | |

## Upgrades

OpenCTI ships weekly releases and a licensed LTS line; we run Community Edition, so we
pin an exact weekly release (D12). CI runs our `compat/` check against the pinned
release **and** the newest one, so a breaking change is visible before we upgrade.
We upgrade on purpose, never automatically. An upgrade saves an inventory and a
backup, changes `OPENCTI_VERSION`, rebuilds our images and compares the inventory: from the settings
application's Upgrade tab (`deploy/upgrade.sh`) or by hand (`docs/runbook.md`).
