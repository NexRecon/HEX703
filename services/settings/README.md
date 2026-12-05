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
- **Look** (#186): a dark "cinematic" theme (near-black stage, light type, white accents, colour only for
  status) with a light variant that follows the system setting; the tabs sit in two pill groups, the pages
  people use and the admin ones (Backups, Upgrade, Setup). No fonts, images or scripts are loaded.
- **Health** tab (#116, #250), the first one and what a person sees after signing in: a dashboard of what the stack monitor (`monitor`, see
  `services/alerting/README.md`) saw at its last check. It loads itself again each minute ("Stop refreshing"
  keeps it still; the sign-in still ends at its time).
  - At a glance: everything works, how many problems are open, or unknown; open problems and recent
    recoveries side by side.
  - Gauges for the PC's CPU, memory and data disk; tiles for the newest backup (age, size, duration, how many
    are kept), alerts not sent, messages waiting and containers running; the open problems with their
    severity, alert code (e.g. `H-S2`, once alerted) and start time.
  - The last 7 days, an hour at a time, for each check group; the last 24 hours of CPU, memory, disk and
    messages; the containers with the most memory and CPU; the last recoveries. Point at a chart for the
    numbers of that half hour.
  - Details: one card per check group, and every watched container and connector as a tile with its state (#185), grouped by role (OpenCTI and its stores, connectors, our add-ons); resting the mouse on a tile, or tabbing to it, says what it is for (#284);
    these names are shown to everyone signed in.
  - When the last check is older than 3 check intervals, the page says the monitor may have stopped and every
    state is shown as unknown; so is anything the monitor could not read, never as zero.
  - It reads the monitor's `health.json` from its volume, mounted read-only; with the `monitor` profile off it
    says the monitor has not reported. Drawn in `dashboard.py` as SVG, with no script and no outside asset.
- **Setup** tab (#117), for OpenCTI administrators only (users with `BYPASS`; the tab is not
  shown to anyone else, and each action asks OpenCTI again). See "Setup tab" below.
- English and Arabic (right to left), switch at the top.

## Sign-in: your own OpenCTI account

Sign in with your **OpenCTI email and password**, the same ones you use for OpenCTI. Or open
"Use an OpenCTI API token instead" and paste a personal token (OpenCTI > your profile, top right >
API access). The page checks them with OpenCTI and then acts **as you**: OpenCTI applies your
rights to every read and write, so nobody can do more through this page than in OpenCTI itself.
The page has no account of its own. Your password or token is kept only in the page's memory for
the session (a random session cookie, `HttpOnly`, `SameSite=Strict`), never on disk or in a log,
and the session ends after `SETTINGS_SESSION_MINUTES` (or Sign out, or a restart of the page).
The browser may offer to remember the email and password like any sign-in form.

With email and password the page calls OpenCTI with HTTP Basic auth. OpenCTI allows that for
users whose role has **Allow basic auth usage** (capability `APIACCESS_USEBASICAUTH`, under
access to the API in Settings > Security > Roles); administrators have it. An analyst without it
gets "OpenCTI did not accept these credentials": add the capability to their role, or let them
use a token.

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
- **LeakRadar** (#137): the account's monitors (label, type, dataset, on or off, and a warning
  when auto unlock is on, since LeakRadar then spends points by itself), an **on/off switch** per
  monitor, and the points left. A monitor with auto unlock on cannot be switched on here: it would
  spend outside the daily cap (#187); turn auto unlock off in LeakRadar first. Replace the LeakRadar key the same way as the bot token: the
  page shows only whether a key is set. After replacing the key, restart `connector-leakradar`
  (button below).
  **Add a dark web watch** (#143): a company, domain, name or word. It becomes a LeakRadar
  `dark_web` monitor on the account's first alert channel, with auto unlock always off; new posts
  that mention it reach OpenCTI as reports.
  **Reveal a full post** (#143): `/leakradar/post?id=<post id>` shows one dark web post in full,
  not redacted, read live from LeakRadar. It needs HEX703 Reveal (or admin), is never stored or cached, and each
  reveal is in the audit log (below).
- **Search** (#161, #176, group HEX703 Search, see Who may do what): search LeakRadar's dark web index for any word, with options:
  - where to search (everything, title, text, or author by exact name);
  - publish dates;
  - forums;
  - order (newest found or newest published);
  - how many to save (25, 100, 250 or all, up to 1,000).

  The page shows the cost before saving: 0 points, since dark web posts are free on our plan, with
  the points left. Save runs in the background a page at a time, and the tab shows its progress.
  It shows the newest
  25 posts as a masked preview with a link to each full post. **Save to OpenCTI**
  stores the word as an observable and each post as its own Report (#174), labelled `leakradar`
  and `dark-web`, with the whole text as found, passwords included (D13, #203). A post already in OpenCTI is updated, never
  duplicated. These are the same Reports as Enrichment > LeakRadar dark web, made as the
  signed-in admin. The preview masking and Report code come from `connectors/leakradar`, not a copy.
  `LEAKRADAR_REVEAL_URL` sets the full post links stored in saved Reports.
  The page makes these LeakRadar calls and no other, and none spends points:
  `GET /notifications`, `GET /profile`, `PATCH /notifications/<id>/active`,
  `GET /notification_methods`, `POST /notifications`, `GET /search/dark-web/post/<id>` and
  `POST /search/dark-web`.
- **Leaked logins tab** (#178, group HEX703 Reveal; unlocking also needs HEX703 Spend): logins stolen by infostealers that LeakRadar found, for a
  domain (employees, customers, third parties) or one e-mail or username.
  - Searching is free and never unlocks.
  - The page shows the counts, which logins are locked, and the cost of unlocking: 1 point per
    newly unlocked login, with points left and today's spend against the daily cap.
  - Results come 25 per page, with Previous and Next links.
  - **Unlock** takes two steps (#187): choosing a number shows a confirm form with the target, the
    group, the number and the most it can cost; only its Unlock button spends. Each confirm form
    holds a one-time code, so a double submit or a stale form spends nothing. Spending stays
    within the daily cap, which is set on the same tab and starts at 0 (spending off).
  - Every unlock goes into a ledger, `/state/leakradar-ledger.jsonl` (600), with who, what and the
    points spent: the balance difference, but never fewer than the logins returned. An unlock with
    no result recorded counts its whole reservation. A line that cannot be read stops spending;
    an admin can set it aside (to `leakradar-ledger.jsonl.broken`), and spending then stays off
    until the next day (UTC).
  - Unlocked passwords show on the page to admins, once, and only under the target they were
    bought for; a LeakRadar error on that page does not hide them.
  - **Save to OpenCTI** stores one Report per target and group, with each unlocked account as an
    Email-Addr or User-Account and its password in the Report (D13, #203). OpenCTI keeps one per value, so saving again never duplicates.
  - D13 (amended) is the decision. `unlock.py` is the only code that spends points.
- **Backups tab** (#282, admins):
  - **Back up now**, the last backup's result, and the backups kept with their sizes.
  - **Automatic backups**: on or off, the time (the server's clock and time zone), the days and how
    many stay. Until saved: every day at 03:30, keeping `BACKUP_KEEP`.
  - The page only writes `deploy/backup/request/request` ("now" or the schedule) and reads
    `deploy/backup/state/` read-only; the root job `deploy/backup-job.sh` checks the request again
    and starts `hex703-backup.service` (docs/runbook.md, Backup). Compose mounts exactly those two folders.
- **Upgrade tab** (#172, admins):
  - **HEX703 and OpenCTI version** shows the running OpenCTI, the newest HEX703 commit on `main` (#294) and
    the newest OpenCTI, with **Check for updates**. A newer OpenCTI that `main` does not use yet is
    flagged in the headline, not shown as up to date.
  - When the server says that commit is newer than what is installed, also with the same OpenCTI,
    **Update now** saves a snapshot (if none for this version) and asks the server's job
    (`deploy/upgrade.sh`, #170) to check `main` again, back up, install, rebuild our add-ons and
    compare.
  - The page only writes `deploy/upgrade/request/request` and reads `deploy/upgrade/state/`
    read-only. Compose mounts exactly those two folders.
  - While an update runs, the card shows the step; afterwards, the result or the failed step.
    The stack stops for a few minutes during the backup, so this page does too.
- **Upgrade check** (#167, on the Upgrade tab): **Save snapshot** before an OpenCTI upgrade and
  **Compare with snapshot** after. It lists what we set up inside OpenCTI: dashboards, labels, users, groups,
  roles, connectors, live streams, retention rules, triggers and counts. Anything removed or a
  count that shrank shows in red; added and grew are new data. It acts as the signed-in admin.
  The snapshot is kept in the `settingsstate` volume (`/state/inventory.json`, 600, part of every
  backup). It is the same check as `deploy/inventory.sh` (docs/runbook.md, Upgrade OpenCTI).
- **Test message:** sends the test message to every destination, in the `ALERT_LANG`
  languages, with the saved channels and token: Telegram with the bot token this tab sets, Slack
  and e-mail with alerting's own senders and the same files and `ALERT_SMTP_*` settings, which
  compose mounts here read-only (#278). The page names each failed send and why (never a secret);
  the settings service log has every one.
- **Restart** alerting, monitor or connector-leakradar, which read their files when they start. This
  goes through its own Docker API proxy (`restart-proxy`, `deploy/restart-proxy.cfg`) that
  answers exactly three requests, `POST /containers/hex703-alerting-1/restart` and the same for
  `hex703-monitor-1` and `hex703-connector-leakradar-1`, on an internal network only the settings page joins. Anything else gets
  403.

Every action is in the audit log.
It cannot touch `.env`, other secrets or other containers. Everything else (connector users,
the live stream, the OpenCTI notification trigger, `.env`) stays a step done by hand, explained
in `docs/setup.md` (#118).

## Who may do what (#195)

Membership of OpenCTI groups decides who may use the LeakRadar tabs; an OpenCTI admin manages
them (Settings > Security > Groups: create each group once, with no extra rights, and add
users). There is no second user store. The page asks OpenCTI again before each action, so a
user removed from a group loses the action at once. OpenCTI admins (`BYPASS`) may do
everything. Every refusal is in the audit log.

| Group | May |
|---|---|
| `HEX703 Search` | the Search tab: search the dark web index, save a search to OpenCTI |
| `HEX703 Reveal` | open a dark web post in full; the Leaked logins tab (it shows unlocked passwords), save logins to OpenCTI |
| `HEX703 Spend` | unlock logins (spends LeakRadar points, within the daily cap); needs `HEX703 Reveal` too, to see the tab |
| `HEX703 Budget` | set the daily points cap; set unreadable ledger lines aside |
| OpenCTI admins only | Setup (channels, bot token, LeakRadar key and monitors, restarts), Upgrade |

A member sees only the tabs of their groups; the other pages answer 404, and other actions 403.
Anyone who can manage OpenCTI's groups (the "Manage access" right, or admin) can add themselves to
these groups, so give that right to admins only.

## Audit log (#193)

`/state/audit.jsonl` (600, in the `settingsstate` volume) has one JSON object per line:
`at` (UTC), `id`, `user_id` and `user` (OpenCTI's id and name), `action`, `target`, `result`
(`ok`, `partial`, `refused`, `failed`, or `started`) and `detail`. Recorded:

- sign-ins (success and failure, with whatever was typed in the e-mail field) and sign-outs;
- searches, opening a full post, and viewing leaked logins (with how many passwords were shown);
- saves to OpenCTI, unlocks, the cap, ledger repair, every Setup and Upgrade action;
- watchlist changes;
- refusals, for example a user who is not an administrator.

Each of these except signing in, out and refusals has two lines with the same `id`: `started` before it, the
result after (a result that shows something is written before it is shown). **What cannot be recorded is neither done nor shown** (the page answers 503), except
signing in and out, so an administrator can still sign in. A `started` line with no result means the
page stopped or could not write in between. Without `SETTINGS_STATE_DIR` or with Setup off there is no
file, only the container log; the page says so when it starts. Values are cut at 300 characters and hold no password, token or
post text, but search terms and e-mail addresses are in there: handle the file as sensitive.

The same lines go to the container log (`... logs settings | grep AUDIT`), which Docker rotates;
the file is the record. It is append-only for the page, which never edits, rotates or deletes it;
root on the server still can.

- **Retention:** kept until an administrator archives it; about 250 bytes per line.
- **Export:** `sudo docker compose -f deploy/docker-compose.yml cp settings:/state/audit.jsonl audit.jsonl`
  (the copy is sensitive).
- **Off-host copy:** the volume is in every backup; the second copy of backups is #197. A restore
  brings back the older file, so export it first.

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
| `SETTINGS_HOSTS` | `127.0.0.1,localhost` | host names the page answers to (`deploy/.env`, #253); add one if it is reached by another name, e.g. the HTTPS proxy's |

## Checked on dev (2026-11-18)

Signed in with a non-admin OpenCTI token (a wrong one gets 401). On a test term: severity
critical → high and back, written as OpenCTI labels; a new `min-score:50` label was refused by
OpenCTI (that user may not create labels) and the page showed the refusal; Remove from watchlist
took off `hex-watch` and the rule labels, Add put `hex-watch` back on the same object; a forged
form (wrong CSRF token) got 403.
