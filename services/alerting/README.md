# service-alerting

Watches OpenCTI's live stream and raises an alert when a new object names a watchlist term
that has alert rules (#16). What alerts and who gets it are both settings, not code:

- **What:** the rules are labels on the watchlist term in OpenCTI (D9, `docs/watchlist.md`):
  `alert:<channel>` sends its alerts to that channel (several allowed), `min-score:<0-100>`
  only when the object scores at least that. A term without an `alert:` label is watched but
  raises nothing. Changes in OpenCTI apply within `ALERT_WATCHLIST_REFRESH_SECONDS`, no restart.
- **Who:** each channel is one line in `deploy/alert-channels.env` (gitignored; start from
  `alert-channels.env.example`): `ALERT_CHANNEL_SOC=telegram:-1001234567890,email:soc@example.org`.
  A term labelled `alert:soc` alerts those destinations. Edit the file and restart the service.

An object alerts when its text (name, description, value, aliases) names the term, matched like
the Telegram collector matches messages: whole words, Arabic-aware, a domain with its
subdomains. Each term and object pair alerts **once**, also across restarts; the watchlist
objects themselves never alert.

**A term added later also checks stored data** (#98): when the service first sees a term with
an `alert:` label, it searches the objects created in the last `ALERT_BACKFILL_DAYS` for it,
confirms each hit with the same matching, and sends at most `ALERT_BACKFILL_MAX` alerts for
that term, marked `[stored data]`; the rest is counted in the log. Each term is looked back
once (remembered in the state, also across restarts). On the service's very first start this
covers the alerting terms that already exist. A term whose search fails is logged and tried again on the next
watchlist read; it never holds up live alerts. Stored objects are searched by name and
description, not aliases.

Delivery to Telegram, Slack and email is #17. Until then each alert is written to the service
log with the term, the object, its score, a link to it in OpenCTI and the channel's
destinations: `sudo docker compose -f deploy/docker-compose.yml logs alerting`.

## Setup

1. Its own OpenCTI user (read only; the role's TAXIIAPI lets it read live streams it is a
   member of):

   ```bash
   deploy/connector-user.sh alerting   # writes deploy/secrets/connector_alerting_token
   ```

2. A live stream for it. The raw stream is for admins only, so in OpenCTI: Data (database
   icon, left bar) > Data sharing > Live streams > **Create Live Stream**: name
   **`hex703 alerting`** (exactly), no filters, started; in **Authorized members** add the
   user `connector-alerting`. The service finds the stream by that name; once it runs, the
   stream's Consumers column shows it.

3. `cp deploy/alert-channels.env.example deploy/alert-channels.env` and set the channels.

4. Add `alerting` to `COMPOSE_PROFILES` in `deploy/.env`, then
   `sudo docker compose -f deploy/docker-compose.yml up -d`.

On its first start it reads from now on (the stream's history is not replayed); after that it
resumes from the last event it handled, kept with the alerts already sent in its state volume.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `OPENCTI_URL` | `http://127.0.0.1:8080` | OpenCTI API |
| `OPENCTI_TOKEN_FILE` | — | its own token (step 1) |
| `ALERT_CHANNEL_<NAME>` | none | channel destinations (`deploy/alert-channels.env`); kinds `telegram`, `slack`, `email`, `log` |
| `ALERT_WATCHLIST_REFRESH_SECONDS` | `60` | how often the rules are re-read (`deploy/.env`) |
| `ALERT_BACKFILL_DAYS` | `30` | how far back a newly added term looks (`deploy/.env`) |
| `ALERT_BACKFILL_MAX` | `20` | most alerts sent for one newly added term (`deploy/.env`) |
| `ALERT_OPENCTI_BASE_URL` | `OPENCTI_URL` | the UI address used in alert links (compose sets `OPENCTI_BASE_URL`) |
| `ALERT_STATE_FILE` | `alerting-state.json` | last event and alerts sent (`/state/...` in the container) |

## Checked on dev (2026-11-17)

With `ALERT_CHANNEL_OWNER=log:dev` and a domain term labelled `hex-watch` + `alert:owner`, a
new report naming a subdomain of it raised one alert to `owner` with a link to the report; an
unrelated report raised none; a keyword term added while the service ran alerted on the next
report without a restart; replaying the same events again raised nothing (raised once); the
term objects themselves raised nothing. Look-back (#98): a report stored before its term
existed raised one `[stored data]` alert when the term was added, and none again after a
restart.
