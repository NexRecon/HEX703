# service-settings

A small page for the watchlist and its alert rules (#34), for people who would rather not edit
labels in OpenCTI by hand. It writes **the same OpenCTI labels** (D9), so OpenCTI stays the
source of truth: what the page shows is read from OpenCTI each time, and an edit in OpenCTI shows
up here at once.

- **Watchlist:** every object labelled `hex-watch` (domain, e-mail, person, organization, tool,
  product, keyword). **Add** a term: the page creates the object in OpenCTI (or finds it, if it
  exists) and labels it `hex-watch`. **Remove from watchlist** takes off `hex-watch` and the
  term's rule labels; the object itself stays in OpenCTI.
- **Alert rules per term:** a toggle per alert channel (`alert:<channel>`, the names from
  `deploy/alerts/alert-channels.env`), severity (`severity:<level>`, #17) and minimum score
  (`min-score:N`). Only these rule labels are changed; other labels are left as they are.
- **Health** tab (#116), for everyone signed in: what the stack monitor (`monitor`, see
  `services/alerting/README.md`) saw at its last check. One card per check group (containers,
  connectors, queues, Elasticsearch, disk): OK, problems, or cannot check; the open problems with
  their severity, alert code (e.g. `H-S2`, once alerted) and start time; the last recoveries.
  When the last check is older than 3 check intervals, the page says the monitor may have
  stopped. It reads the monitor's `health.json` from its volume, mounted read-only; with the
  `monitor` profile off it says the monitor has not reported.
- **Setup** tab (#117), for OpenCTI administrators only (users with `BYPASS`; the tab is not
  shown to anyone else, and each action asks OpenCTI again). See "Setup tab" below.
- **Guide** tab (#118), for everyone signed in: the setup steps the page cannot or must not do
  (they need the server's shell, OpenCTI's admin screens, or a secret typed by hand), in order
  for a new machine, each with its commands: the machine, first start, `deploy/.env`,
  connector users, API keys, the Telegram collector login, the alerting live stream, alert
  channels and bot, the stack monitor, and OpenCTI's bell trigger. Where it can be read
  safely, a step shows whether it is done: connectors active and the `hex703 alerting` live
  stream (read with your own token: without the right it says "cannot check"), channels and
  bot token (from the Setup tab's files), the monitor reporting (its `health.json`). The steps
  live in `src/service_settings/guide.py`; change them there when a setup step changes.
- English and Arabic (right to left), switch at the top.

## Sign-in: your own OpenCTI account

Paste your **personal OpenCTI API token** (OpenCTI > your profile, top right > API access). The
page checks it with OpenCTI and then acts **as you**: OpenCTI applies your rights to every read
and write, so nobody can do more through this page than in OpenCTI itself. The page has no token
of its own. Your token is kept only in the page's memory for the session (a random session
cookie, `HttpOnly`, `SameSite=Strict`), never on disk or in a log, and the session ends after
`SETTINGS_SESSION_MINUTES` (or Sign out, or a restart of the page). A token is used rather than
your password so the password never passes through our code.

Creating a **new** label (e.g. the first `min-score:55`) needs "Manage labels" in OpenCTI; without
it the page shows OpenCTI's refusal. An admin creates the label once (or sets the rule once in
OpenCTI), after which anyone with edit rights can use it.

## Setup tab (#117)

What it can do, and nothing more:

- **Alert channels:** add, change or delete a channel and its destinations
  (`telegram:<chat id>`, `log:<name>`, `email:<address>`, `slack:<channel>`). Each address is
  checked by kind, so no line break or other setting can be written. It edits only the
  `ALERT_CHANNEL_*` lines of `deploy/alerts/alert-channels.env`; comments and other lines stay.
- **Alert bot:** replace the Telegram bot token (`deploy/secrets/telegram_alerting_bot_token`).
  The page shows only whether a token is set; it never reads the token back to the browser and
  never logs it. The file is rewritten in place and stays 600.
- **Test message:** sends the test message to every destination, in the `ALERT_LANG`
  languages, with the saved channels and token. The result per destination is in the settings
  service log.
- **Restart** alerting or monitor, which read the channels and the token when they start. This
  goes through its own Docker API proxy (`restart-proxy`, `deploy/restart-proxy.cfg`) that
  answers exactly two requests, `POST /containers/hex703-alerting-1/restart` and the same for
  `hex703-monitor-1`, on an internal network only the settings page joins. Anything else gets
  403.

Every action is logged with who did it:
`sudo docker compose -f deploy/docker-compose.yml logs settings | grep SETUP`.
It cannot touch `.env`, other secrets or other containers. Everything else (connector users,
the live stream, the OpenCTI notification trigger, `.env`) stays a step done by hand, explained
in the Guide tab.

## Setup

Add `settings` to `COMPOSE_PROFILES` in `deploy/.env`, then
`sudo docker compose -f deploy/docker-compose.yml up -d`, and open
`http://127.0.0.1:${SETTINGS_PORT}` (default 8090). It is published on `OPENCTI_BIND`, like the
OpenCTI UI (127.0.0.1 by default: only this machine). Every form carries a CSRF token, the
sign-in form too (so another site cannot sign you in as someone else); requests for any other
host name than `SETTINGS_HOSTS` are refused (DNS rebinding); idle connections close after 30 s
and bodies are capped at 64 KB; pages are served with a strict Content-Security-Policy and are
never cached. The session cookie has no `Secure` flag while the page is plain http on
127.0.0.1; it gets one with TLS (#20).

| Setting | Default | Meaning |
|---|---|---|
| `SETTINGS_PORT` | `8090` | port on `OPENCTI_BIND` (`deploy/.env`) |
| `SETTINGS_LANG` | `en` | default page language, `en` or `ar` |
| `SETTINGS_SESSION_MINUTES` | `60` | how long a sign-in lasts |
| `SETTINGS_HOSTS` | `127.0.0.1,localhost` | host names the page answers to; add one if it is reached by another name |

## Checked on dev (2026-11-18)

Signed in with a non-admin OpenCTI token (a wrong one gets 401). On a test term: severity
critical → high and back, written as OpenCTI labels; a new `min-score:50` label was refused by
OpenCTI (that user may not create labels) and the page showed the refusal; Remove from watchlist
took off `hex-watch` and the rule labels, Add put `hex-watch` back on the same object; a forged
form (wrong CSRF token) got 403.
