# connector-leakradar

Sends what LeakRadar found for our monitors to OpenCTI: **one Report per LeakRadar alert**
(a "notification run"), labelled `leakradar`, marked TLP:AMBER, authored by "LeakRadar".

**It never spends LeakRadar points.** The client sends only GET requests, only to
`/notifications`, `/notification_runs` and `/notification_runs/<id>/items`, and refuses any
`unlock` parameter before a request is built (`tests/test_client.py` proves it). LeakRadar
itself can still spend points when a monitor has `auto_unlock` on; every pass logs a warning
for each such monitor, so turn it off in LeakRadar unless you mean it.

## What reaches OpenCTI

| LeakRadar | OpenCTI |
|---|---|
| An alert (run) | A Report `LeakRadar alert <run id>: <monitored term>`, published at the alert's send time. The description gives the monitor type, dataset, counts and points spent, and lists up to 50 results; the rest are counted |
| The monitored term | An observable in the Report: Domain-Name, Email-Addr, or Text (raw-file monitors search free text) |
| A raw-file result | A line: path in the leaked file, container, block number, when LeakRadar saw it. Locked: no content |
| A credential result | A line: masked username, URL, date, password strength. **Never the password or the full username** |
| A dark-web result | A line: title, author, target, forum, date, link, and the first 300 characters of the post. Secrets are removed first (`redact.py`): credential pairs, password, token and key values, keys, hashes; e-mail addresses are masked (`j***@corp.example`). Ends with a **full post** link to the settings page, which shows the post unredacted to admins, read live and never stored (`LEAKRADAR_REVEAL_URL`, #145) |

Only the fields listed in `stix.py` (`ITEM_FIELDS`) are read from a result, so nothing else
LeakRadar sends can reach OpenCTI. Ids are stable (from run id, term and send time): a second
run of the same alert updates the same Report and creates nothing new. Field names follow
LeakRadar's API spec (`https://docs.leakradar.io/openapi.json`), checked against a free read of
our account.

## Status

| Step | Issue |
|---|---|
| Free-read client | #10 |
| Alerts to OpenCTI as reports | #11 |
| Dark web posts with redacted text | #139 |
| Score against the watchlist | #12 |
| Paid unlocks on analyst approval, daily cap, ledger | #56 |

## Setup

1. The LeakRadar key in its own file, filled in by hand (docs/SECRETS.md):

   ```bash
   printf 'CHANGE_ME' > deploy/secrets/leakradar_token && chmod 600 deploy/secrets/leakradar_token
   # now replace CHANGE_ME with the key in an editor; never paste it into chat or a command line
   ```

2. Its own OpenCTI user, and the `leakradar` label created as the admin:

   ```bash
   deploy/connector-user.sh leakradar leakradar
   ```

3. Add `leakradar` to `COMPOSE_PROFILES` in `deploy/.env`, then
   `sudo docker compose -f deploy/docker-compose.yml up -d --build connector-leakradar`.

| Setting (`deploy/.env`) | Default | Meaning |
|---|---|---|
| `LEAKRADAR_POLL_MINUTES` | `60` | minutes between passes |
| `LEAKRADAR_FIRST_RUN_DAYS` | `60` | how many days of alerts the first pass sends |

The connector keeps the send time of the newest alert it sent in its `leakradarstate` volume,
so a restart sends no old alerts again. Find the reports in OpenCTI: Analyses > Reports, label
`leakradar`.
