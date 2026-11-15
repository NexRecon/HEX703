# Architecture — the map

## The idea in one picture

```text
             ┌──────────────────── HEX703 (private) ────────────────────┐
 Sources     │  our add-ons (Python 3.12 + pycti)        official OpenCTI │  Analysts
 LeakRadar ──┼─> connectors/leakradar ─┐                 (unmodified, LTS)│
 RSS feeds ──┼─> connectors/rss ───────┼──> OpenCTI API ──> OpenCTI ──────┼─> OpenCTI UI
 NVD / KEV ──┼─> official connectors ──┘                     │           │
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
- **Our connectors** exist only for sources with no official connector (LeakRadar, our RSS
  choices). They turn source records into STIX 2.1 and send them through `pycti`.
- **Our services** read from OpenCTI (API or live stream) and act: alerts, reports.
- **Scoring against company assets** happens in our connectors before data reaches
  OpenCTI, so OpenCTI holds the score as a normal field (confidence, labels, score).

## Repository layout and lanes

Each top-level folder is a **lane**. One PR stays in one lane (plus its tests).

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
| Where | developer laptop (~14 GB RAM) | Ubuntu PC, 32 GB |
| OpenCTI | same LTS version as prod, small Elasticsearch heap | LTS, full sizing |
| Data | real sources with dry-run / low limits (e.g. LeakRadar never spends points) | real sources, full limits |
| Difference | values in `.env` only — same compose file | |

## Upgrades

OpenCTI ships weekly releases and an LTS line. Prod runs LTS. CI runs our
`compat/` check against the current LTS **and** the newest release, so a breaking
change is visible before we upgrade. Upgrading = changing one version in `.env`.
