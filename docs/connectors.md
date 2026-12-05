# Official connectors

Official OpenCTI connector images, unmodified, defined in `deploy/docker-compose.yml` and
pinned to `OPENCTI_VERSION` (D12). Each is off until its profile is listed in
`COMPOSE_PROFILES` in `deploy/.env`. Each runs as **its own OpenCTI user**, never the admin
token (#69): before enabling one, create its user and token file (once per machine):

```bash
deploy/connector-user.sh --official <profile>   # e.g. mitre; writes secrets/connector_<profile>.env
```

The user joins OpenCTI's built-in **Connectors** group (role **Connector**: register as a
connector, import, enrich, labels and markings; no BYPASS, users or settings), confidence 100
like the official data it imports. Its token is `OPENCTI_TOKEN=...` in
`secrets/connector_<profile>.env` (`600`, never printed). Without that file the connector fails
at start (and the stack monitor reports it). Only the worker keeps the admin token.

| Profile | What it adds | Key file (by hand, `600`) |
|---|---|---|
| `datasets` | OpenCTI reference data: countries, regions, sectors (weekly); companies only if `DATASETS_COMPANIES_FILE_URL` is set (upstream follows the datasets repo's master branch, like the built-in country and sector URLs: `https://raw.githubusercontent.com/OpenCTI-Platform/datasets/master/data/companies.json`). Turn it on first: other connectors link to these countries and sectors (a country created earlier under its ISO code, e.g. `TR`, is renamed in place through the dataset's aliases; checked on dev) | none |
| `mitre` | MITRE ATT&CK: techniques, groups, software, mitigations (weekly) | none |
| `kev` | CISA Known Exploited Vulnerabilities | none |
| `epss` | EPSS score on every new Vulnerability (FIRST API, enrichment) | none |
| `cve` | NVD CVEs: the last `CVE_MAX_DATE_RANGE` days on first start, then new and changed ones; the full history only with `CVE_PULL_HISTORY=true` (below) | `cve.env`: `CVE_API_KEY=<NVD key>` |
| `otx` | AlienVault OTX pulses since `ALIENVAULT_PULSE_START_TIMESTAMP` from the subscribed feeds | `otx.env`: `ALIENVAULT_API_KEY=<key>` |
| `virustotal` | VirusTotal enrichment, on demand only (free key: 500 lookups/day) | `virustotal.env`: `VIRUSTOTAL_TOKEN=<key>` |
| `ransomware` | Ransomware victim posts from ransomware.live (free API: its recent-victims list on first start, then new posts; no history pull; victim domains kept, leak-site domains and post links off, D10). Victims are not scored against the watchlist yet (#70) | none |

RSS and Atom sources need no connector: OpenCTI ingests them itself, configured in the UI
(`docs/runbooks/rss-feeds.md`); turn on `report-links` (below) so their reports get linked.

## Our own connectors

Built from this repo (`connectors/<name>/Dockerfile`) by `docker compose up`, also off until
their profile is listed in `COMPOSE_PROFILES`. They read secrets as files (D11) and use their
own OpenCTI user, never the admin token: `deploy/connector-user.sh` creates it (#85).

| Profile | What it adds | Files and settings |
|---|---|---|
| `telegram` | Messages naming a watchlist term in the Telegram chats listed in OpenCTI, text only (`connectors/telegram/README.md`) | `secrets/telegram_api_hash`, `secrets/telegram_session` (login step in the README), `secrets/connector_telegram_token` (`deploy/connector-user.sh telegram telegram asset-match`); `TELEGRAM_API_ID`, `TELEGRAM_POLL_SECONDS`, `TELEGRAM_FIRST_RUN_MESSAGES` in `.env` |
| `leakradar` | LeakRadar leak alerts and dark web monitor findings as Reports, and Enrichment > LeakRadar dark web on demand (`connectors/leakradar/README.md`) | `secrets/leakradar_token` (by hand), `secrets/connector_leakradar_token` (`deploy/connector-user.sh leakradar leakradar dark-web`), `secrets/connector_leakradar-darkweb.env` (`deploy/connector-user.sh --official leakradar-darkweb`); `LEAKRADAR_*` in `.env` |

| `nvd-kev` | NVD details (CVSS v3/v2, CWE, advisory links) for CISA KEV CVEs that have none, and CISA's required action, due date and ransomware use as a Note on each KEV CVE (#75), and the label `exploit-public` plus a note of links on CVEs whose NVD references are tagged Exploit (#76), daily (`connectors/nvd-kev/README.md`) | `secrets/connector_nvd-kev_token` (`deploy/connector-user.sh --confidence 100 nvd-kev exploit-public`), `secrets/nvd_api_key` (the `cve.env` key, raw); `NVD_KEV_INTERVAL_HOURS`, `NVD_EXPLOIT_FIRST_RUN_DAYS` in `.env` |

| `report-links` | Links the CVEs, countries and marked indicators named in reports that have no links (e.g. RSS items), every 15 minutes (`connectors/report-links/README.md`) | `secrets/connector_report-links_token` (`deploy/connector-user.sh --confidence 100 report-links`); `REPORT_LINKS_INTERVAL_MINUTES`, `REPORT_LINKS_FIRST_RUN_DAYS` in `.env` |

| `alerting` | Our service (`services/alerting`): alerts when a new object names a watchlist term with `alert:<channel>`; channels in `deploy/alerts/alert-channels.env` | `secrets/connector_alerting_token` (`deploy/connector-user.sh alerting hex-alert sev:critical sev:high sev:medium`), a live stream named `hex703 alerting` (README); `ALERT_WATCHLIST_REFRESH_SECONDS` in `.env` |
| `monitor` | Our stack monitor (`services/alerting`, `health.py`): alerts when a container stops or turns unhealthy, a connector goes inactive, a queue backs up or the disk fills (#21); runs with `docker-proxy`, a read-only Docker API | `secrets/connector_monitor_token` (`deploy/connector-user.sh monitor hex-alert sev:critical sev:high`); `MONITOR_*` in `.env` |
| `settings` | Our settings page (`services/settings`): the watchlist and its alert rules (channels, severity, min-score) as OpenCTI labels, signed in with your own OpenCTI email and password, or API token (#34) | none (each person's own sign-in); `SETTINGS_*` in `.env` |

| `reporting` | Our service (`services/reporting`): PDF reports (vulnerability priorities, an asset), run on demand with `docker compose run --rm reporting ...` | `secrets/connector_reporting_token` (`deploy/connector-user.sh reporting`); `REPORT_LANG`, `REPORT_TOP`, `REPORT_DETAIL_TOP`, `REPORT_DAYS`, `REPORT_MARKING` in `.env` |

After a change to our connectors' code is merged, deploy it with the steps in
[START-HERE.md](START-HERE.md), Working on the production PC (under the stack lock).

Keys: NVD at nvd.nist.gov/developers/request-an-api-key, OTX in the OTX account settings,
VirusTotal in the account's API key page. Put the real value in the file with an editor;
never a `CHANGE_ME` line (it stops the whole stack, `docs/SECRETS.md`).

## Old CVEs: KEV details (b) or the full history (a)

CISA keeps adding old CVEs to KEV; outside the `cve` import window they have no CVSS or
advisory links (#77). Two ways to fill them:

- **(b) light, the default:** the `nvd-kev` profile looks up only the KEV CVEs that lack a
  score, one NVD request each. Measured on dev: 1,389 CVEs in 24 minutes on the first pass, then a
  handful a day (`connectors/nvd-kev/README.md`).
- **(a) full history, for the prod PC:** `CVE_PULL_HISTORY=true` and `CVE_HISTORY_START_YEAR`
  (default 2019; CVSS 3.1 dates from 2019) in `deploy/.env`, then
  `sudo docker compose -f deploy/docker-compose.yml up -d connector-cve`. The connector then
  imports every CVE since that year once, about 30,000-40,000 a year (hundreds of thousands
  of queue messages): give it the prod PC's workers (`WORKER_REPLICAS`), watch the queue
  (Order and limits for a full first import, below), and set it back to `false` afterwards. With (a) done, `nvd-kev` finds little left.

## Turn one on

One at a time: the first import of a large source fills the queues (the old platform's
2026-11-01 overload). The first-import limits are settings in `deploy/.env`
(`CVE_MAX_DATE_RANGE`, `ALIENVAULT_PULSE_START_TIMESTAMP`, see `.env.example`). Measured on
dev: a cve first start with 30 days fetched in 7 minutes and queued about 93,000 messages,
about 1.5–1.8 hours of work for one worker (`WORKER_REPLICAS=1`); each new CVE also queues an
EPSS lookup when `epss` is on. An otx first start from 2026-10-01 imported 328 pulses in
about 4 minutes and queued about 296,000 messages (about 3 hours with `WORKER_REPLICAS=2`, about 1,500 a minute): pick a
later `ALIENVAULT_PULSE_START_TIMESTAMP` for a quicker start.

```bash
# 1. for cve/otx/virustotal: create its key file first
install -m 600 /dev/null deploy/secrets/otx.env && nano deploy/secrets/otx.env
# 2. add the profile, e.g. COMPOSE_PROFILES=datasets,mitre,kev,epss,otx in deploy/.env, then:
sudo docker compose -f deploy/docker-compose.yml up -d
# 3. watch it: Integrations > Deployed in OpenCTI, or its log
sudo docker compose -f deploy/docker-compose.yml logs --tail 50 connector-otx
```

### Order and limits for a full first import (#14)

Done on the production PC (2026-11-22 to 2026-11-29, `WORKER_REPLICAS=3`, about 2,300-3,000
messages a minute). Turn on the next one only when the previous one's queue is 0 (the settings
page's Health tab, queues card):

| # | Profile | First import on prod | Limit |
|---|---|---|---|
| 1 | `datasets` | 660 objects, seconds | none |
| 2 | `mitre` | about 29,000 objects, 9-12 minutes | none |
| 3 | `kev` | about 9,300 messages, 7 minutes | none |
| 4 | `epss` | nothing queued: one lookup per new CVE (enrichment) | none |
| 5 | `ransomware` | about 960 messages, 2 minutes | none |
| 6 | `cve` | the last 30 days, then new ones | `CVE_MAX_DATE_RANGE=30`; the full history is a separate choice (Old CVEs, above) |
| 7 | `otx` | pulses from the start date | `ALIENVAULT_PULSE_START_TIMESTAMP` |
| 8 | `nvd-kev` | details for KEV CVEs that lack them | `NVD_EXPLOIT_FIRST_RUN_DAYS` |
| 9 | `virustotal` | nothing: runs only when someone asks for an enrichment | none |

**It is done** when every queue is 0 and each connector's runs in OpenCTI (Integrations >
Deployed, the connector, its works) end *complete* with no errors. Count imported objects as an
administrator: the monitor's and connectors' own users see only what they need, so their counts
are lower (MITRE showed 15 attack patterns to the monitor user, 1,547 to others).

**Run a connector's import again** (for example a first import that was cut short): reset its
state in OpenCTI (Integrations > Deployed, the connector, *Reset the connector state*), then
`sudo docker compose -f deploy/docker-compose.yml restart connector-<profile>`. It imports
everything again; existing objects are updated, not duplicated. MITRE downloads its files from
GitHub without a time limit: if its run stays *in progress* with an empty queue and no CPU, the
download stalled; restart it (its state is still empty, so it starts over).

Turn one off: remove its profile, then
`sudo docker compose -f deploy/docker-compose.yml up -d --remove-orphans`.

## Known issue

`CONNECTOR_AUTO_CREATE_SERVICE_ACCOUNT=true` (one OpenCTI account per connector) crashes on
first start in pycti 7.261109.0 (`KeyError: 'name'` in `opencti_connector_helper.py`), so
`deploy/connector-user.sh --official` creates the same kind of account by hand (#69): a user in
OpenCTI's own Connectors group. On an upgrade where the option works, it could replace that.
