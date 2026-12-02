# HEX703 Threat overview dashboard

A first-look dashboard for analysts, built only from OpenCTI's own dashboard widgets
(Community Edition). Global first, in the style of OpenCTI's default Home, with a Syria
section at the end. OpenCTI's own Home stays the default; this dashboard sits under
Dashboards > Custom dashboards. File: `docs/runbooks/threat-overview.dashboard.json`.

## Import

Dashboards > Custom dashboards > the upload icon (left of Import from Hub) >
`docs/runbooks/threat-overview.dashboard.json`. Share it with the analysts' group:
dashboard > ⋮ > Manage access. To replace an older copy: import the new file, check it,
then delete the old one (⋮ > Delete).

The file is OpenCTI's own export (Dashboard > ⋮ > Export), so countries and labels are
stored by their STIX ids and the import works on any HEX703 platform. To change the
dashboard: edit it in OpenCTI, export it, and replace the file in a PR.

## Make it everyone's Home

After the import, as an admin:
1. Dashboard > ⋮ > **Manage access**: add **Everyone** with *Can view*, so every user can open it.
2. Settings > Security > Groups > **Default** (and **Administrators**) > Update > **Default dashboard**: HEX703 Threat overview.

A user's own choice (Profile > Default dashboard) still wins over the group's.

## What it shows

From the top:

| Panel | Data |
|---|---|
| HEX703 tools | Links to the settings page, each with who may open it: Watchlist and alert rules and Health (everyone), dark web Search (group `HEX703 Search`), Setup (alerts, LeakRadar watches; admins). The links use `http://127.0.0.1:8090` (Watchlist: `/watchlist`, since Health opens first); edit the text widget if people reach the settings page at another address |
| Counts | Intrusion sets, malware, reports, indicators, known-exploited CVEs, HEX703 alerts (Notes labelled `hex-alert`), each with its 24-hour change |
| How to read | One line: "last 3 months" counts by when data was added to OpenCTI (see Known limits) |
| Most active threats / targeted victims / active malware | `targets` and `uses` relationships of the last 3 months, by source or target (bars, polar chart) |
| Targeted countries | `targets` relationships to countries, last 3 months; a full-width map centred on the Middle East |
| Latest reports, most active vulnerabilities | Newest reports; CVEs with the most relationships in the last 3 months |
| ATT&CK techniques, most active threats (list), indicator types, KEV by severity | `uses` to attack patterns; threats by relationship count; indicators by observable type; CISA KEV CVEs by CVSS severity |
| Latest HEX703 alerts | Alert notes, newest first |
| Syria and its neighbours | Reports naming Syria (and those from Telegram), KEV CVEs named with Syria, threat links to Syria and its neighbours (Iraq, Israel, Jordan, Lebanon, Palestine, Saudi Arabia, Turkey, Iran, and the Middle East region), those threats and their techniques, and the watchlist terms (`hex-watch`) |
| Leaks (LeakRadar) | Count of dark web findings (Reports labelled `dark-web`: dark web monitor alerts and Enrichment > LeakRadar dark web searches), count of all LeakRadar alerts (`leakradar`), and the newest dark web findings. Each finding's Report lists the posts as found (D13) with a *full post* link to the settings page's reveal page (group `HEX703 Reveal`) |

Names in the lists and rows in the tables open their OpenCTI page; bars and chart segments
do not (OpenCTI's charts are not clickable).

## Needs

- Data from the official connectors (`docs/connectors.md`): MITRE, OTX, ransomware.live,
  KEV, EPSS, CVE. Empty connectors give empty panels, not errors.
- The labels `hex-alert` (alerting), `telegram` (Telegram collector) and `hex-watch`
  (watchlist) exist once those services have run.
- The Syria report counts fill when the Telegram collector or a feed links a report to the
  Syria country; keep Syria's English and Arabic names as aliases on the Country
  (`connectors/telegram/README.md`).
- The Leaks counts and list fill from the LeakRadar connectors (`connectors/leakradar`): the
  labels `leakradar` and `dark-web` are created by `deploy/connector-user.sh leakradar leakradar dark-web`.

## Known limits

- "Last 3 months" panels count relationships by when they were added to OpenCTI
  (`created_at`), not by when the activity happened. For the first 3 months after a
  platform is filled they include its whole initial load, background knowledge such as
  MITRE ATT&CK included, so long-known groups lead the rankings. After that the panels
  show only what feeds brought in during the window, and rankings can change sharply.
  Do not present them as "most active right now" without that caveat. OpenCTI's own
  Home works the same way.
- The map repeats the world when zoomed far out: OpenCTI's map widget sets only the
  starting zoom and centre.
- Colours, fonts and card styles are OpenCTI's own; the dashboard chooses panels, order,
  sizes and chart types.
