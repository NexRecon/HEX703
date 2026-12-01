# HEX703

The company's private threat-intelligence platform: **official OpenCTI** (unmodified, Community Edition)
plus our own add-ons: source connectors, alerting, PDF reports and a settings application.

**Status (2026-11-30):** pre-beta. The platform and its add-ons run on real data; known bugs and
the work order are in [#210](https://github.com/HEX-TEAM703/HEX703/issues/210).
**New here? Read [docs/START-HERE.md](docs/START-HERE.md).**

## What it does today

- **Collects:** MITRE ATT&CK, CVE, CISA KEV, OTX, ransomware leak sites, RSS, Telegram chats (text
  only), leaked credentials and dark web posts (LeakRadar).
- **Enriches:** CVEs with EPSS and NVD details; observables with VirusTotal, on request.
- **Watches:** a watchlist kept in OpenCTI (names, domains, e-mails, any term, Arabic included),
  with alerts to Telegram and alert notes in OpenCTI.
- **Searches:** LeakRadar's dark web index from an OpenCTI Enrichment button, and, for admins, the
  dark web and leaked logins from the settings application. Paid unlocks stay off by default, behind a daily cap (D13).
- **Shows:** a Threat overview and a CVE priorities dashboard in OpenCTI.
- **Reports:** PDFs in English and Arabic.
- **Runs itself:** nightly backup, retention, stack monitor, and an update to the tested OpenCTI
  release from the settings application, with a before/after inventory.

## Documents

| Read | For |
|---|---|
| [docs/START-HERE.md](docs/START-HERE.md) | new contributor: state, warnings, what to work on |
| [AGENTS.md](AGENTS.md) | the rules (humans and AI agents) |
| [CONTRIBUTING.md](CONTRIBUTING.md) | setup and daily flow |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | the map: components, lanes, environments |
| [docs/DECISIONS.md](docs/DECISIONS.md) | why things are the way they are |
| [docs/setup.md](docs/setup.md) | set up a new machine, every step done by hand, in order |
| [docs/admin-guide.md](docs/admin-guide.md) | administrators: daily checks, people and rights, changing the server |
| [docs/analyst-guide.md](docs/analyst-guide.md) | analysts: dashboards, alerts, watchlist, leaks |
| [docs/data-flow.md](docs/data-flow.md) | where data comes from, where it is kept, what leaves the machine |
| [docs/troubleshooting.md](docs/troubleshooting.md) | symptom, then what to check |
| [docs/runbook.md](docs/runbook.md) | start, stop, log in, upgrade the stack |
| [docs/watchlist.md](docs/watchlist.md) | add what HEX703 watches, and alert rules |
| [docs/SECRETS.md](docs/SECRETS.md) | every secret file: who reads it, how to get it |
| [docs/connectors.md](docs/connectors.md) | turn on the official connectors (MITRE, KEV, EPSS, CVE, OTX, VirusTotal) |
| [docs/runbooks/cve-view.md](docs/runbooks/cve-view.md) | which CVEs to patch or defend first: KEV, EPSS, CVSS tiers and a country lens |
| [docs/runbooks/threat-overview.md](docs/runbooks/threat-overview.md) | the HEX703 Threat overview dashboard: global first, Syria and its neighbours at the end |
| [docs/runbooks/rss-feeds.md](docs/runbooks/rss-feeds.md) | add an RSS source in OpenCTI (no code) and the sources checked so far |
| [ROADMAP.md](ROADMAP.md) | milestones; live status on the HEX703 project board |

Private: do not share code, data or logs outside the company.
