# RSS feeds: add a source

OpenCTI ingests RSS and Atom feeds itself (Community Edition): no connector, no code. Each new
item becomes a Report with the item's text and a link back to it. Adding or removing a feed is
done in the UI, so new sources need no deploy (#15).

## Add a feed

Integrations (left bar) > Available > Built-in ingestion > **RSS Feed** > Create
(labels as in OpenCTI 7.261109.0):

| Field | Set it to |
|---|---|
| Name | the source, e.g. `Check Point Research` |
| RSS Feed URL | the feed address from the list below |
| Automatically create a service account | on: a dedicated account per feed, so its Reports are traceable and it holds no admin rights |
| Confidence level | leave the default unless the source is weaker than usual |
| Import from date | about 30 days back for the first run (the form says empty means every item the feed offers; not tested here) |
| Default report types | `threat-report` |
| Default author | an Organization for the source (create it once: Entities > Organizations) |
| Default marking definitions | `TLP:CLEAR` for public sources |
| Verify SSL certificate | on |

Running feeds are listed under Integrations > Deployed (type RSS Feed) with their last run and
status; start, stop or edit one from its card. A failed run (e.g. the site timed out) is
logged and tried again on the next scheduled run. Check the result under Analyses > Reports.

## Links in the reports

OpenCTI's RSS ingestion creates Reports with the text and the link only. The `report-links`
add-on (`connectors/report-links`, profile `report-links`) then links the CVEs, countries and
marked indicators (hashes, defanged addresses) the text names, within its next pass (15
minutes by default). That is what brings RSS reporting into the CVE view's country lens 2.

## Sources checked (2026-11-17)

Each URL answered with a valid feed and recent items when checked from the dev laptop. Pick per
need; one at a time, and watch the first import.

**Threat research (English), strong on Middle East actors**

| Source | Feed URL | Notes |
|---|---|---|
| Check Point Research | `https://research.checkpoint.com/feed/` | frequent Middle East and Iran-nexus reporting |
| Palo Alto Unit 42 | `https://unit42.paloaltonetworks.com/feed/` | |
| Microsoft Threat Intelligence | `https://www.microsoft.com/en-us/security/blog/topic/threat-intelligence/feed/` | |
| Google Threat Intelligence (Mandiant) | `https://cloudblog.withgoogle.com/topics/threat-intelligence/rss/` | |
| ESET WeLiveSecurity | `https://feeds.feedburner.com/eset/blog` | 100 items per fetch |
| SentinelLabs | `https://www.sentinelone.com/labs/feed/` | |
| Recorded Future | `https://www.recordedfuture.com/feed` | mixed research and marketing |
| Kaspersky Securelist | `https://securelist.com/feed/` | slow to answer from here; may time out |

**Advisories**

| Source | Feed URL |
|---|---|
| CISA advisories | `https://www.cisa.gov/cybersecurity-advisories/all.xml` |
| CERT-EU advisories | `https://cert.europa.eu/publications/security-advisories-rss` |

**Digital rights and spyware in the region (English / Arabic)**

| Source | Feed URL | Notes |
|---|---|---|
| Citizen Lab | `https://citizenlab.ca/feed/` | spyware and targeting of people in the region |
| SMEX (English) | `https://smex.org/feed/` | Beirut-based, MENA digital security |
| SMEX (Arabic) | `https://smex.org/ar/feed/` | |
| Access Now | `https://www.accessnow.org/feed/` | |

**Syria news (context, not threat intelligence)**

| Source | Feed URL | Notes |
|---|---|---|
| Syria Direct | `https://syriadirect.org/feed/` | English |
| North Press Agency | `https://npasyria.com/en/feed/` | English |
| The Syrian Observer | `https://syrianobserver.com/feed` | English |

General news feeds bring many items with no security content; prefer the research and
regional sources, and use Telegram watchlist matching (`connectors/telegram`) for Syrian chatter.

**Checked and not usable as-is:** Cisco Talos (feed refused, 403/404), Group-IB (no feed found),
Enab Baladi (refuses automated fetching, 403), Amnesty Tech (empty feed). General security news
(The Hacker News, BleepingComputer) works but repeats the vendors above.
