# Data flow

Where HEX703's data comes from, where it is kept, and what leaves the machine. The parts are
in [ARCHITECTURE.md](ARCHITECTURE.md); why they work this way is in [DECISIONS.md](DECISIONS.md).

## In

| Source | Through | Lands in OpenCTI as | Details |
|---|---|---|---|
| MITRE ATT&CK, CISA KEV, EPSS, NVD CVEs, AlienVault OTX, ransomware.live, OpenCTI datasets | official connectors | threats, techniques, vulnerabilities, reports, countries | [connectors.md](connectors.md) |
| NVD details for KEV CVEs, exploit references | `connectors/nvd-kev` | fields, notes and the label `exploit-public` on vulnerabilities | [README](../connectors/nvd-kev/README.md) |
| RSS and Atom feeds | OpenCTI's own feed ingestion | reports; `connectors/report-links` then links the CVEs, countries and indicators they name | [runbooks/rss-feeds.md](runbooks/rss-feeds.md) |
| Listed Telegram chats | `connectors/telegram` | a report per message that names a watchlist term, text only | [README](../connectors/telegram/README.md) |
| LeakRadar alerts and dark web monitors | `connectors/leakradar` | reports labelled `leakradar` (and `dark-web`), posts as found (D13) | [README](../connectors/leakradar/README.md) |
| LeakRadar searches and unlocks by a person | the settings page, Search and Leaked logins tabs | reports, as the signed-in user | [README](../services/settings/README.md) |
| VirusTotal, LeakRadar dark web (on demand) | enrichment connectors, when someone clicks Enrichment | enrichment of that object | [connectors.md](connectors.md) |
| The watchlist and alert rules | people, on the settings page or in OpenCTI | labels `hex-watch`, `alert:<channel>`, `severity:<level>`, `min-score:N` (D9) | [watchlist.md](watchlist.md) |

Every connector and service writes as its own OpenCTI user, never the admin, except the
settings page, which acts as the person signed in.

## Kept

| What | Where |
|---|---|
| All intelligence | OpenCTI: Elasticsearch, MinIO (files), Redis, RabbitMQ (queues), on an internal network only OpenCTI and the stack monitor join |
| What each collector already sent | its state volume (e.g. `leakradarstate`), so a restart sends nothing twice |
| Alerts already sent | the alerting service's state volume |
| LeakRadar ledger, upgrade snapshot | the `settingsstate` volume |
| Who gets alerts | `deploy/alerts/alert-channels.env` |
| Secrets | `deploy/secrets/`, one file each ([SECRETS.md](SECRETS.md)) |
| Backups | `BACKUP_DIR`: every volume, `.env`, secrets and alert channels, nightly, the newest `BACKUP_KEEP` |

How long data stays: [runbook.md](runbook.md), Retention (off by default except temporary
files; objects labelled `hex-keep` or `hex-watch` are never deleted).

## Out

Only these leave the machine:

| To | What | When |
|---|---|---|
| Each source's API (NVD, OTX, KEV, EPSS, MITRE, ransomware.live, Telegram, LeakRadar) | the requests a collector needs to fetch new data | on its schedule |
| VirusTotal | the observable value an analyst enriches | on click only |
| LeakRadar | the terms of the monitors set on the Setup tab; the value an analyst enriches or searches; the target of a logins search or unlock | when set or clicked; enrichment never sends objects marked TLP:RED, TLP:AMBER+STRICT or PAP:RED |
| Telegram (alert bot) | alert messages to the configured channels, and the backup alert (unit name and time only) | on each alert |

Our add-ons send nothing else. OpenCTI's own outbound calls follow its settings. OpenCTI and the
settings page listen on `OPENCTI_BIND` (the machine itself by default) until TLS (#20).
