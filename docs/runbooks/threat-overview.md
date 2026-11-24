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

## What it shows

From the top:

| Panel | Data |
|---|---|
| Counts | Intrusion sets, malware, reports, indicators, known-exploited CVEs, HEX703 alerts (Notes labelled `hex-alert`), each with its 24-hour change |
| Most active threats / targeted victims / active malware | `targets` and `uses` relationships of the last 3 months, by source or target (bars, polar chart) |
| Targeted countries | `targets` relationships to countries, last 3 months; a full-width map centred on the Middle East |
| Latest reports, most active vulnerabilities | Newest reports; CVEs with the most relationships in the last 3 months |
| ATT&CK techniques, most active threats (list), indicator types, KEV by severity | `uses` to attack patterns; threats by relationship count; indicators by observable type; CISA KEV CVEs by CVSS severity |
| Latest HEX703 alerts | Alert notes, newest first |
| Syria and its neighbours | Reports naming Syria (and those from Telegram), KEV CVEs named with Syria, threat links to Syria and its neighbours (Iraq, Israel, Jordan, Lebanon, Palestine, Saudi Arabia, Turkey, Iran, and the Middle East region), those threats and their techniques, and the watchlist terms (`hex-watch`) |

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

## Known limits

- The map repeats the world when zoomed far out: OpenCTI's map widget sets only the
  starting zoom and centre.
- Colours, fonts and card styles are OpenCTI's own; the dashboard chooses panels, order,
  sizes and chart types.
