# service-reporting

PDF reports from OpenCTI data, made on the server (#18), so a big report never runs in a
browser tab. Run on demand; each run writes one PDF to `reports/` at the repo root (gitignored).

```bash
sudo docker compose -f deploy/docker-compose.yml run --rm reporting vulnerabilities
sudo docker compose -f deploy/docker-compose.yml run --rm reporting vulnerabilities-detail
sudo docker compose -f deploy/docker-compose.yml run --rm reporting asset example.com
```

| Report | What it shows |
|---|---|
| `vulnerabilities` | The CVE priority tiers of the CVE view (`docs/runbooks/cve-view.md`): known exploited (CISA KEV), likely exploited (EPSS >= 0.1), critical (CVSS >= 9); the count of each and its newest `REPORT_TOP` CVEs with CVSS, EPSS and date. A short brief |
| `vulnerabilities-detail` | The same tiers and counts, then the newest `REPORT_DETAIL_TOP` CVEs of each tier, one block per CVE: CVSS score, severity and vector; EPSS with its percentile; known exploited, and CISA's required action, due date and ransomware use (from the note the `nvd-kev` connector adds); CWE; public exploit (`exploit-public` label); linked threats (up to 50); the description (first 600 characters, then "...") and up to 5 advisory links. When there are more threats or links than that, the block says how many are shown. A "what to fix this week" brief |
| `asset <term>` | One watchlist term (or any word): whether it is on the watchlist and its alert channels, all reports of the last `REPORT_DAYS` days that name it (confirmed with the same matching as alerts: whole words, Arabic-aware, a domain with its subdomains), and the CVEs (by CVSS, with KEV) and countries those reports link |

Every page carries the HEX703 signature: the wordmark and report title on top, and the
marking, generation time and "page n of N" at the foot. Fonts are Noto
(OFL): Noto Sans, with Noto Naskh Arabic for Arabic text, shaped with HarfBuzz, so Arabic
names render joined and in order. All texts come from `locales/` (`report.*` keys); `--lang ar`
gives right-to-left pages (text right-aligned, labels right of their values, table columns
mirrored). There is no logo file in the repo yet;
the header uses the HEX703 wordmark.

The marking is computed from what the report shows: the watchlist term, the reports, CVEs and
countries, or the CVEs, their CISA notes and linked threats. The strictest marking of each type
(TLP, PAP, ...) is printed; anything without a TLP counts as `REPORT_MARKING`. Statements
(copyright lines) are listed at the end. A marking the reporting user cannot read stops the run
instead of printing a weaker one.

## Setup

```bash
deploy/connector-user.sh reporting   # its own OpenCTI user; writes deploy/secrets/connector_reporting_token
mkdir -p reports                     # as your user: otherwise Docker creates it as root and the report cannot be written
```

Then the `run` commands above (the `reporting` profile does not need to be in
`COMPOSE_PROFILES`: it only runs when asked).

## Settings (`deploy/.env`)

| Setting | Default | Meaning |
|---|---|---|
| `REPORT_LANG` | `en` | report language (`en`, `ar`); `--lang` overrides it per run |
| `REPORT_TOP` | `25` | CVEs listed per tier in the vulnerability report |
| `REPORT_DETAIL_TOP` | `10` | CVEs per tier in the detailed vulnerability report |
| `REPORT_DAYS` | `30` | how far back an asset report looks |
| `REPORT_MARKING` | `TLP:AMBER` | counts as the marking of content that has no TLP. A text that is not an OpenCTI marking is printed as it is, next to the content's own |

By hand, outside Docker: `OPENCTI_TOKEN_FILE=deploy/secrets/connector_reporting_token uv run
python -m service_reporting vulnerabilities` (writes to `./reports`, or `REPORT_DIR`).

## Checked on dev (2026-11-17)

Both reports rendered from live data, also in the Docker image: the vulnerability report
(2 pages; tiers 1,781 / 594 / 6,416 like the dashboard) and an asset report for "Siemens"
(5 pages; 11 reports, their CVEs by CVSS with KEV flags, Germany). An asset report for an
Arabic term rendered the Arabic joined and in order.
