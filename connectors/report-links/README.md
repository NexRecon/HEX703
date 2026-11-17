# connector-report-links

Links what a report's text names, for reports that arrive with no linked objects: OpenCTI's
own RSS ingestion (`docs/runbooks/rss-feeds.md`) creates reports with text and a link only
(#94). Every `REPORT_LINKS_INTERVAL_MINUTES` it reads the reports created since its last pass
that have no objects, oldest first, and adds to each report:

- **CVEs** named in the text: the CVE's Vulnerability (the same id OpenCTI gives it, so it
  merges into the existing one, KEV and NVD details included).
- **Countries** named in the text, from each Country's name and aliases in OpenCTI
  (Arabic-aware; add the names people write as aliases, e.g. Syria and the Arabic name).
- **Marked indicators:** file hashes (MD5, SHA-1, SHA-256) and network indicators the author
  defanged (`hxxp://`, `evil[.]com`, `1.2.3[.]4`). Plain links and names in the prose are not
  taken, and defanged private or reserved addresses are skipped as examples.

A mention is not a claim: only containment in the report is added, no relationship. The
matching is shared with the Telegram collector (`libs/hex_common`: `textmatch`, `countries`).
Each report is looked at once (the point it got to is kept in its state volume); a report that
names nothing stays as it is.

## Setup

```bash
deploy/connector-user.sh --confidence 100 report-links   # its own user; writes deploy/secrets/connector_report-links_token
```

Confidence 100: the reports it adds to are stored at 100, and OpenCTI refuses an update from a
user with lower confidence than the object. Then add `report-links` to `COMPOSE_PROFILES` in
`deploy/.env` and `sudo docker compose -f deploy/docker-compose.yml up -d`.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `OPENCTI_URL` | `http://127.0.0.1:8080` | OpenCTI API |
| `OPENCTI_TOKEN_FILE` | — | its own token (above) |
| `REPORT_LINKS_INTERVAL_MINUTES` | `15` | minutes between passes (`deploy/.env`) |
| `REPORT_LINKS_FIRST_RUN_DAYS` | `30` | how far back the first pass looks (`deploy/.env`) |
| `REPORT_LINKS_STATE_FILE` | `report-links-state.json` | the point it got to (`/state/...` in the container) |

## Checked on dev (2026-11-17)

31 reports without links (28 from the CISA RSS test feed): 26 got links, 874 in all (860 CVEs,
14 countries), in one pass. Two Siemens firmware advisories account for about 800 of the CVEs:
they list the Linux kernel CVEs of the bundled firmware. "Siemens Desigo, Gridscale" got
Germany and CVE-2026-111497, and the CVE view's lens 2 for Germany lists that CVE.
