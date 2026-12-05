# service-alerting

Watches OpenCTI's live stream and raises an alert when a new object names a watchlist term
that has alert rules (#16). What alerts and who gets it are both settings, not code:

- **What:** the rules are labels on the watchlist term in OpenCTI (D9, `docs/watchlist.md`):
  `alert:<channel>` sends its alerts to that channel (several allowed), `min-score:<0-100>`
  only when the object scores at least that. A term without an `alert:` label is watched but
  raises nothing. Changes in OpenCTI apply within `ALERT_WATCHLIST_REFRESH_SECONDS`, no restart.
- **Who:** each channel is one line in `deploy/alerts/alert-channels.env` (gitignored; start from
  `alert-channels.env.example`): `ALERT_CHANNEL_SOC=telegram:-1001234567890,email:soc@example.org`.
  Its folder is mounted read-only and the file is read at start (`ALERT_CHANNELS_FILE`), so
  restart alerting and monitor after a change; an admin can edit it and restart both from the
  settings page's Setup tab (#117).
  A term labelled `alert:soc` alerts those destinations. Edit the file and restart the service.

An object alerts when its text (name, description, value, aliases) names the term, matched like
the Telegram collector matches messages: whole words, Arabic-aware, a domain with its
subdomains. Each term and object pair alerts **once**, also across restarts; the watchlist
objects themselves never alert.

**Events OpenCTI no longer holds** (#223): OpenCTI keeps about the newest 2,000,000 events in
its stream and, after a longer outage, resumes from the oldest one it still has, without an
error. The service compares that first event (from the stream's `connected` event) with the
last one it handled; when events may be gone it logs an error and looks back over every
alerting term again, as below, over at least the days since its last event. The same per-term
cap and once-only keys apply, and such alerts are marked `[stored data]`.

**A term added later also checks stored data** (#98): when the service first sees a term with
an `alert:` label, it searches the objects created in the last `ALERT_BACKFILL_DAYS` for it,
confirms each hit with the same matching, and sends at most `ALERT_BACKFILL_MAX` alerts for
that term, marked `[stored data]`; the rest is counted in the log. Each term is looked back
once (remembered in the state, also across restarts). On the service's very first start this
covers the alerting terms that already exist. A term whose search fails is logged and tried again on the next
watchlist read; it never holds up live alerts. Stored objects are searched by name and
description, not aliases.

**Delivery (#17): a code outside, the details inside.** Telegram is outside the company and
keeps bot chats on its servers unencrypted, so it never gets the details. Each alert gets a
**code**: a severity letter and a running number, `C-17` (critical), `H-18` (high), `M-19`
(medium). The severity is the term's `severity:<level>` label (`docs/watchlist.md`, default
medium); stack problems are `C-S…` (OpenCTI, Elasticsearch or a core container down, disk full)
or `H-S…` (the rest), numbered apart.

- **Telegram** gets the code, the severity and the kind of term only:
  `🔔 HEX703 C-17: critical alert on a watchlist term (domain). Details in OpenCTI.` No term, no report
  name, no link, no OpenCTI address.
- **OpenCTI** gets the alert in full as a **Note** authored by `HEX703`, abstract
  `[C-17] domain 'example.com' matched Report "..."`, with the object, score, severity and a
  link, labelled `hex-alert` and `sev:<level>`, attached to the matched object and carrying
  its markings (a TLP:AMBER report gives a TLP:AMBER note). Search the code to find it. These
  notes never raise alerts themselves (they name the term; the service skips `hex-alert`).
- **OpenCTI's own notifications:** an admin creates one live trigger on the analysts' group
  (docs/setup.md, step 11): entity type **Note**, label **hex-alert**, event **creation**,
  notifier "User interface". New alerts then appear under each member's bell icon, with a link.

**Ransomware victims (#70).** The official ransomware.live connector writes a Report per
victim post ("*group* has published a new victim: *name*", type `Ransomware-report`, author
`Ransomware.Live`) linking the victim organization, its domain, country, sector and the group.
Such a report naming a watchlist term is **always critical** (`C-…`), whatever the term's own
severity: the term is listed on a leak site. So is the victim's domain observable from
Ransomware.Live. Only that author counts: an analyst's report of the same type is a normal
alert. Telegram says `critical alert (ransomware victim post) on a watchlist term
(organization)`; the note opens with "Ransomware victim post". The victim's separate
Organization object does not alert again for its name (the report's title carries it), only for
a term found elsewhere in it (description, website). A term's `min-score` still applies first;
victim reports carry the connector's confidence, 100.

The logs keep everything too. `log:`, `slack:` and `email:` destinations get the same short
text as Telegram (#106): the code, severity and term kind, never the details.

- **Slack:** `slack:<name>` posts to the incoming webhook of that name, one
  `<name>=<webhook URL>` line per destination in `deploy/secrets/alert_slack_webhooks`
  (docs/SECRETS.md). Create the webhook in the Slack workspace, for the channel it should post to.
- **E-mail:** `email:<address>` through the company's SMTP server: `ALERT_SMTP_HOST`,
  `ALERT_SMTP_PORT` (465: TLS from the start; any other port: STARTTLS, required),
  `ALERT_SMTP_USER` and `ALERT_SMTP_FROM` in `deploy/.env`, the password in
  `deploy/secrets/alert_smtp_password`. The subject is the alert's first line. The mail
  server's certificate must be one the container trusts (a public CA); an untrusted one is
  logged as a refusal and retried every 10 minutes.
- A kind set up wrong (no webhook of that name, no SMTP host) is logged at start; its alerts are
  kept and retried every 10 minutes like a refusal, and the other kinds go on. After filling in a
  file or setting, restart alerting and monitor.

Texts come from `locales/` in
`ALERT_LANG`: `en`, `ar`, or `en,ar` for both languages in each message (one message, one
under the other). A chat's queue waits 30 s after its first alert, so a burst (one LeakRadar run
of many posts, a large save) is gathered; more than 3 waiting, or more than
`ALERT_MAX_PER_MINUTE` (messages to one chat in any minute), go out as **one digest** listing the
first 15 and counting the rest (#190). A send that fails stays queued and is retried (after
Telegram's `retry_after`, at least 30 s); the alerting service keeps its queue in its state volume,
so alerts not yet sent survive a restart. A refusal (unknown chat, bot removed, revoked token:
Telegram 400/401/403/404) keeps the alerts too: they are retried every 10 minutes, with an error
in the log each time, until the chat or the token is fixed. Up to 1,000 alerts are listed per
chat; beyond that they are counted in the next digest, never dropped (each one is in OpenCTI as
its note). If the note cannot be stored in OpenCTI, the alert is held back and the stream event
is retried; after 3 tries the code goes out anyway, with an error in the log that it has no note,
so one note OpenCTI refuses cannot stall alerting. The stack monitor below sends through the same
bot and limits.

### Telegram: the alert bot

1. In Telegram, @BotFather > `/newbot`; copy the token it gives into the secret file, by hand
   (it never goes in chat, issues or git):
   `nano deploy/secrets/telegram_alerting_bot_token` (the file exists, mode 600; create it with
   `install -m 600 /dev/null deploy/secrets/telegram_alerting_bot_token` on a new machine).
2. Add the bot to the group (or open a private chat with it) and send it any message; then
   read the chat id (a group id starts with `-`):
   `printf 'url = "https://api.telegram.org/bot%s/getUpdates"\n' "$(cat deploy/secrets/telegram_alerting_bot_token)" | curl -sK - | jq '.result[].message.chat | {id, title}'`
3. In `deploy/alerts/alert-channels.env`: `ALERT_CHANNEL_OWNER=telegram:<chat id>` (several
   destinations comma-separated), then restart: `sudo docker compose -f deploy/docker-compose.yml up -d alerting monitor`.
4. Test every configured destination, once per `ALERT_LANG` language: the settings page's Setup
   tab, **Test message** (it names each failed send and why), or
   `sudo docker compose -f deploy/docker-compose.yml run --rm alerting python -m service_alerting.send --test`

## Stack monitor (#21)

The same image also runs `python -m service_alerting.health` as the compose service `monitor`:
it alerts when the stack itself breaks, so a stopped service is noticed within minutes. Every
`MONITOR_INTERVAL_SECONDS` it checks:

- **Containers** of the `hex703` compose project: not running (a stopped container stays
  listed as exited) or unhealthy. `compose run` jobs (reports) and containers labelled
  `hex703.monitor: "off"` (`secrets-check`, which ends by design) are skipped. Telegram,
  LeakRadar alerts, NVD/KEV, report links and alerting keep a heartbeat (`hex_common.heartbeat`,
  #242) and are unhealthy when no pass was completed for two intervals plus 30 minutes (alerting:
  when the stream was not read for 32 minutes; a start gives at least 30). A long first pass can
  therefore alert and recover by itself. One container's last pass:
  `sudo docker inspect -f '{{json .State.Health}}' hex703-connector-telegram-1`.
- **OpenCTI:** its API answers; every connector that is not built in is active (OpenCTI marks
  one inactive when its heartbeat stops); no connector queue holds more than `MONITOR_QUEUE_MAX`;
  no connector run stays in progress longer than `MONITOR_RUN_MAX_HOURS` with nothing queued (an
  official connector can hang there, as MITRE's download did, #307).
- **Elasticsearch:** cluster status is not red; its data disk is at most
  `MONITOR_DISK_MAX_PERCENT` full (the stack's data volumes share that disk).
- **Backup** (#250): the newest one, as `deploy/backup.sh` reports it in this volume (`backup.json`), is older
  than `MONITOR_BACKUP_MAX_HOURS` (0: not watched), or none was reported while the monitor ran that long. A
  restored machine shows the age of the older one until its first backup.
- **Alerts not sent** (#250): the oldest alert in alerting's outbox has waited 30 minutes (steady
  sending, where the oldest keeps changing, is not a problem, #280). Counted only.

A problem alerts after `MONITOR_FAILS_BEFORE_ALERT` checks in a row (a restart or a short
blip is not an alert), once; when it clears, `HEALTH OK ... recovered` is logged. Alerts go to
the channels named in `MONITOR_CHANNELS` (from `deploy/alerts/alert-channels.env`), sent like the
watchlist alerts (Delivery above), recoveries too, and logged:
`sudo docker compose -f deploy/docker-compose.yml logs monitor | grep HEALTH`.
Problems are kept in memory, so a restart of the monitor alerts again on what is still broken.
After each check the monitor writes what it saw to `/state/health.json` in its volume (open
problems with their codes and start times, the last 10 recoveries, the check time; every watched
container (with its CPU and memory) and connector, the PC's CPU, memory and load, the newest backup, how
many alerts wait, one point each 5 minutes of the last day, and for each hour of the last week which groups
were bad (#185, #250); no secrets, no alert text and no destination),
which the settings page shows in its Health tab (#116).
While Docker, OpenCTI or Elasticsearch cannot be reached, that is the alert, and what was
already wrong inside it is not reported as recovered. The monitor starts even when OpenCTI is
down, and reports it.

**Docker access** goes through `docker-proxy` (tecnativa/docker-socket-proxy) with our own
rules (`deploy/docker-proxy.cfg`): it answers `GET /containers/json`, the container list, and one
container's numbers (`/containers/<id>/stats?stream=false&one-shot=true`, #250), and nothing else. The image's own `CONTAINERS=1` would also allow inspect, logs, export and archive,
i.e. every container's environment, files and secrets; checked on dev that those, and any
write, get 403. The proxy sits on its own internal network (`dockerapi`, no route out) that only
the monitor joins. The monitor's OpenCTI user has `MODULES` (connector and queue state) and
knowledge create for its alert notes; no delete, merge or admin.

A connector removed from `COMPOSE_PROFILES` stays registered in OpenCTI and is then reported as
not active; delete it in OpenCTI (Data > Ingestion > Connectors) when it is gone for good.

Wazuh (host intrusion detection) does not come back for this: container, queue and disk health
is covered here; Wazuh would be a separate decision about host security.

## Setup

1. Its own OpenCTI user (the role's TAXIIAPI lets it read live streams it is a member of),
   and the labels its alert notes carry:

   ```bash
   deploy/connector-user.sh alerting hex-alert sev:critical sev:high sev:medium
   ```

2. A live stream for it. The raw stream is for admins only, so in OpenCTI: Data (database
   icon, left bar) > Data sharing > Live streams > **Create Live Stream**: name
   **`hex703 alerting`** (exactly), no filters, started; in **Authorized members** add the
   user `connector-alerting`. The service finds the stream by that name; once it runs, the
   stream's Consumers column shows it.

3. `cp deploy/alert-channels.env.example deploy/alerts/alert-channels.env` and set the channels
   (or set them in the settings page's Setup tab, #117).

4. For the stack monitor: `deploy/connector-user.sh monitor hex-alert sev:critical sev:high`
   (writes `deploy/secrets/connector_monitor_token`; its own role: `MODULES` for connector and
   queue state, knowledge create for its alert notes) and set
   `MONITOR_CHANNELS` in `deploy/.env`.

5. Add `alerting` (and `monitor`) to `COMPOSE_PROFILES` in `deploy/.env`, then
   `sudo docker compose -f deploy/docker-compose.yml up -d`.

On its first start it reads from now on (the stream's history is not replayed); after that it
resumes from the last event it handled, kept with the alerts already sent in its state volume.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `OPENCTI_URL` | `http://127.0.0.1:8080` | OpenCTI API |
| `OPENCTI_TOKEN_FILE` | — | its own token (step 1) |
| `ALERT_CHANNEL_<NAME>` | none | channel destinations (`deploy/alerts/alert-channels.env`); kinds `telegram`, `slack`, `email`, `log` |
| `ALERT_WATCHLIST_REFRESH_SECONDS` | `60` | how often the rules are re-read (`deploy/.env`) |
| `ALERT_BACKFILL_DAYS` | `30` | how far back a newly added term looks (`deploy/.env`) |
| `ALERT_BACKFILL_MAX` | `20` | most alerts sent for one newly added term (`deploy/.env`) |
| `ALERT_OPENCTI_BASE_URL` | `OPENCTI_URL` | the UI address used in alert links (compose sets `OPENCTI_BASE_URL`) |
| `ALERT_LANG` | `en` | language of alert messages: `en`, `ar`, or `en,ar` for both (`deploy/.env`) |
| `ALERT_MAX_PER_MINUTE` | `20` | messages per chat a minute; more at once go as one digest |
| `TELEGRAM_BOT_TOKEN_FILE` | — | the alert bot's token (read only if a `telegram:` destination is set) |
| `MONITOR_CHANNELS` | `owner` | channels that get stack health alerts (`deploy/.env`) |
| `MONITOR_INTERVAL_SECONDS` | `60` | seconds between health checks |
| `MONITOR_FAILS_BEFORE_ALERT` | `3` | failed checks in a row before an alert |
| `MONITOR_QUEUE_MAX` | `10000` | messages in one connector queue before an alert |
| `MONITOR_RUN_MAX_HOURS` | `12` | a connector run in progress this long with an empty queue is stuck; `0`: not watched (#307) |
| `MONITOR_DISK_MAX_PERCENT` | `85` | Elasticsearch data disk use before an alert |
| `MONITOR_BACKUP_MAX_HOURS` | `26` | age of the newest backup before an alert; `0`: not watched (set it with `BACKUP_ENABLED=false`) (`deploy/.env`) |
| `MONITOR_OUTBOX_FILE` | `/alerting/outbox.json` | alerting's outbox, counted for **Alerts not sent** (compose mounts it read-only) |
| `ALERT_STATE_FILE` | `alerting-state.json` | last event and alerts sent (`/state/...` in the container) |

## Checked on dev (2026-11-17)

With `ALERT_CHANNEL_OWNER=log:dev` and a domain term labelled `hex-watch` + `alert:owner`, a
new report naming a subdomain of it raised one alert to `owner` with a link to the report; an
unrelated report raised none; a keyword term added while the service ran alerted on the next
report without a restart; replaying the same events again raised nothing (raised once); the
term objects themselves raised nothing. Look-back (#98): a report stored before its term
existed raised one `[stored data]` alert when the term was added, and none again after a
restart.

Stack monitor (#21): stopping `connector-epss` raised `HEALTH ALERT container
hex703-connector-epss-1 is exited` 2 min 36 s later (60 s checks, 3 in a row); starting it
again logged `recovered` at the next check. A healthy stack raised nothing.
