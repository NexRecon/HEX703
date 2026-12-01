# connector-leakradar

Sends what LeakRadar found for our monitors to OpenCTI: **one Report per LeakRadar alert**
(a "notification run"), labelled `leakradar` (and `dark-web` for dark web findings, #151), marked TLP:AMBER, authored by "LeakRadar".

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
| A dark-web result | Its own Report (#174, see below), and in the alert a block (#159): the title in bold, then one field per line: author, target, forum, published, link, and text (the first 300 characters of the post). The text is stored as found, passwords included (D13, #203). Ends with a **full post** link to the settings page, which shows the post unredacted to admins, read live and never stored (`LEAKRADAR_REVEAL_URL`, #145) |

Only the fields listed in `stix.py` (`ITEM_FIELDS`) are read from an alert's result, so nothing else
LeakRadar sends with it can reach OpenCTI. `redact.py` masks Report names
(shown in alerts and logs) and the Search preview in Settings, as best effort; there it also blanks
hashes and other runs of 32 or more letters and digits, which the description keeps. An e-mail on the watchlist
matches a post's description, where addresses are stored as found (#201). Ids are stable (from run id, term and send time): a second
run of the same alert updates the same Report and creates nothing new. An alert whose data cannot
become a Report is logged (`run <id> skipped`) and passed over, so it cannot block later alerts;
a LeakRadar or OpenCTI outage stops the pass, and the next pass retries it (#188). Field names follow
LeakRadar's API spec (`https://docs.leakradar.io/openapi.json`), checked against a free read of
our account.

## Status

| Step | Issue |
|---|---|
| Free-read client | #10 |
| Alerts to OpenCTI as reports | #11 |
| Dark web posts stored as found (D13) | #203 |
| Full-post link to the settings page | #145 |
| Enrichment > LeakRadar dark web (on-demand search) | #149 |
| Score against the watchlist | #12 |
| Paid unlocks within a daily cap, with a ledger (in Settings) | #178 |

## Setup

1. The LeakRadar key in its own file, filled in by hand (docs/SECRETS.md):

   ```bash
   printf 'CHANGE_ME' > deploy/secrets/leakradar_token && chmod 600 deploy/secrets/leakradar_token
   # now replace CHANGE_ME with the key in an editor; never paste it into chat or a command line
   ```

2. Its own OpenCTI user, and the `leakradar` and `dark-web` labels created as the admin:

   ```bash
   deploy/connector-user.sh leakradar leakradar dark-web
   ```

3. Add `leakradar` to `COMPOSE_PROFILES` in `deploy/.env`, then
   `sudo docker compose -f deploy/docker-compose.yml up -d --build connector-leakradar`.

| Setting (`deploy/.env`) | Default | Meaning |
|---|---|---|
| `LEAKRADAR_POLL_MINUTES` | `60` | minutes between passes |
| `LEAKRADAR_FIRST_RUN_DAYS` | `60` | how many days of alerts the first pass sends |

## PDF export (#181)

OpenCTI's own PDF export (Report > Content, "Mappable main content") prints only a Report's
**content** field; it does not print the description, so a Report with no content gives a blank
page. Each Report we send therefore has its text in both. In the content every value is escaped,
so nothing in a post can render or load, and the post's line breaks are kept.

- A Report saved before this change gets its content when it is saved again.
- Saving a post again replaces the content, including edits made to it in OpenCTI.
- OpenCTI's export collapses repeated spaces, and its fonts have no Arabic letters.

## On-demand dark web search (#149)

In OpenCTI, open a Domain-Name, Email-Addr, Text or Organization, then **Enrichment** (the
cloud icon) > **LeakRadar dark web**. It searches LeakRadar's dark web index for the value, which
is free: a search unlocks nothing. It sends back **one Report per post** (#174),
`Dark web: <post title>`, linked to that entity:
- the whole post text as found (up to 20,000 characters), the forum link and the full post link as external
  references;
- a post the search returned truncated is read in full first; if that read fails, the post is saved
  as the search returned it and the status says how many were saved as preview only (#188);
- the Report's id comes from LeakRadar's post id, so the same post saved again (another word,
  day, alert or click) updates that Report and links the new entity, and is never duplicated;
- OpenCTI also computes an id from a Report's name and published time and merges Reports that share
  it, so the post id sets the milliseconds of the published time: two posts with the same title and
  date stay two Reports, except about 1 pair in 1000 (#201).

Dark web monitor alerts contain their posts' Reports the same way. An entity marked TLP:RED, TLP:AMBER+STRICT or PAP:RED is never sent
to LeakRadar. It runs only
when clicked (`auto` off).

It is the `connector-leakradar-darkweb` service, with the same image and its own OpenCTI user in
OpenCTI's Connectors group (an enrichment connector must register, which our connector role
cannot):

```bash
deploy/connector-user.sh --official leakradar-darkweb   # writes secrets/connector_leakradar-darkweb.env
sudo docker compose -f deploy/docker-compose.yml up -d connector-leakradar-darkweb
```

| Setting (`deploy/.env`) | Default | Meaning |
|---|---|---|
| `LEAKRADAR_DARKWEB_MAX` | `25` | newest posts listed per click (max 100) |

The connector keeps the send time of the newest alert it sent in its `leakradarstate` volume,
so a restart sends no old alerts again. Find the reports in OpenCTI: Analyses > Reports, label
`leakradar`.
