# connector-report-links

Links what a report's text names, for reports that arrive with no linked objects: OpenCTI's
own RSS ingestion (`docs/runbooks/rss-feeds.md`) creates reports with text and a link only
(#94). Every `REPORT_LINKS_INTERVAL_MINUTES` it reads the reports created since its last pass
that have no objects but do have a link to their source (RSS items always do), oldest first,
and adds to each report what its text names. An analyst's draft without a source link is left
alone; label any report `hex-no-links` to keep it out.

- **CVEs** named in the text: the CVE's Vulnerability (the same id OpenCTI gives it, so it
  merges into the existing one, KEV and NVD details included).
- **Countries** named in the text, from each Country's name and aliases in OpenCTI
  (Arabic-aware; add the names people write as aliases, e.g. Syria and the Arabic name).
- **Marked indicators:** network indicators the author defanged (`hxxp://`, `evil[.]com`,
  `evil[.]com/path`, `1.2.3[.]4:443`); plain links and names in the prose are not taken,
  defanged private addresses are skipped as examples, and defanged file names
  (`payload[.]exe`) are not taken as domains. File hashes (MD5, SHA-1, SHA-256) only when the
  text talks about indicators or hashes (an IOC section, "SHA256", "hash"), so a git commit id
  in a patch note is not taken.

A mention is not a claim: only containment in the report is added, no relationship. Objects
it creates carry the author "HEX703 report links" and confidence 75, below official data, so
linking an existing CVE never overwrites its fields. The
matching is shared with the Telegram collector (`libs/hex_common`: `textmatch`, `countries`).
Each report is looked at once (the point it got to is saved after every report in its state
volume); a report that names nothing stays as it is. One value OpenCTI rejects does not cost the
report its other links. Links that failed, or that a stop or an outage cut off, are kept in the
state file and tried again after the new reports, up to 100 reports a pass in turn. Each failure is
logged at ERROR. After 7 days and at least 3 tries a report is given up, whatever the failure, and
the log says "given up". A waiting report that is deleted, labelled `hex-no-links`, no longer has
its source link or cannot be read is not linked; it waits for the same time (it may come back) and
the pass summary counts it as "not found".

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
| `REPORT_LINKS_STATE_FILE` | `report-links-state.json` | the point it got to and the links to try again (`/state/...` in the container) |

## Checked on dev (2026-11-17)

After review: a test report with a source link naming CVE-2026-41940, Syria, a defanged test
domain and an MD5 under "Indicators of compromise" got all four (the existing CVE kept its
confidence 100); a draft without a source link naming a CVE was left alone. Earlier run:

31 reports without links (28 from the CISA RSS test feed): 26 got links, 874 in all (860 CVEs,
14 countries), in one pass. Two Siemens firmware advisories account for about 800 of the CVEs:
they list the Linux kernel CVEs of the bundled firmware. "Siemens Desigo, Gridscale" got
Germany and CVE-2026-111497, and the CVE view's lens 2 for Germany lists that CVE.
