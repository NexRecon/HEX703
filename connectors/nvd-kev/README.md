# connector-nvd-kev

Fills in NVD details for CISA KEV CVEs that have none (#77). The CVE connector imports only
recent CVEs (`CVE_MAX_DATE_RANGE` days), so an older CVE that CISA adds to the KEV list
arrives from the `kev` connector without CVSS score, CWE or advisory links. Once a day
(`NVD_KEV_INTERVAL_HOURS`) this connector asks OpenCTI for KEV CVEs with no CVSS score (v3 or
v2), looks each one up in the NVD API by its id, and imports the details onto the same
Vulnerability: description, CVSS v3.x (NVD's own score before a vendor's) and v2, CWE, and the
NVD page and advisory links as external references. Same fields and author ("NIST NVD") as the
official CVE connector.

**CISA's own fields (#75).** The official `kev` connector keeps only CISA's short description
and drops what CISA asks defenders to do. In the same daily pass this connector reads CISA's KEV
catalog (the file the `kev` connector reads) and adds a Note, authored by CISA, with abstract
**"CISA KEV: required action"** to each KEV CVE in OpenCTI that has none yet: the required
action, due date, known ransomware campaign use, date added and CISA's notes (advisory links).
On a CVE page it shows under Notes. The first pass adds one per KEV CVE (1,781 on dev); later
passes add only new KEV entries. A CVE that has its note keeps it as written: if CISA rewords
an entry later, the note is not updated.

**Public exploits (#76).** NVD tags each CVE reference (Exploit, Patch, Vendor Advisory, ...);
the official CVE connector keeps the URLs but drops the tags. In the same daily pass this
connector reads every NVD record modified since its last pass (in bulk, 2,000 a request; the
first pass looks back `NVD_EXPLOIT_FIRST_RUN_DAYS`), and each CVE in OpenCTI with a reference
tagged **Exploit** gets the label **`exploit-public`** and a Note "Public exploit references
(NVD)" listing those links; when NVD's links change, that note's text is replaced, so write your
own remarks in a Note of your own, not in this one. (Notes added before #200 stay untouched:
such a CVE gets one new note beside them when NVD next changes its record, and only that one is
updated.) The label is a filter in the CVE list: e.g. tier 3 (critical, low EPSS) **and**
`exploit-public` is "critical, and someone has published how to exploit it". The label is added
to the CVE (its other fields stay as they are); the point up to which NVD was read is kept in
the `nvdkevstate` volume. A period NVD changes while it is read (a record can be skipped) is
read again as shorter periods; one that never holds still, a record NVD sends without a CVE id,
or a busy NVD, stops the read there:
what came before is used, the log says at ERROR "NVD read in full only up to ...", and the next
pass goes on from that point. "Exploit" is NVD's tag: a proof of concept as well as a working
exploit; no tag, no label.

This is option (b), light. Option (a), the CVE connector's full history, is a setting
(`docs/connectors.md`); with it on, KEV CVEs already have their scores and this connector finds
nothing to do.

## Setup

1. Its own OpenCTI user. Confidence 100: the KEV entries are stored at 100, and OpenCTI refuses
   an update from a user with lower confidence than the object.

   ```bash
   deploy/connector-user.sh --confidence 100 nvd-kev exploit-public   # token + the label it sets
   ```

2. The NVD API key as a raw file. It is the same key as `CVE_API_KEY` in `secrets/cve.env`:

   ```bash
   (umask 077; sed -n 's/^CVE_API_KEY=//p' deploy/secrets/cve.env > deploy/secrets/nvd_api_key)
   ```

3. Add `nvd-kev` to `COMPOSE_PROFILES` in `deploy/.env`, then
   `sudo docker compose -f deploy/docker-compose.yml up -d`.

## Cost (measured on dev, 2026-11-17)

First pass with an NVD key: 1,389 KEV CVEs without a score, all 1,389 filled in (none missing
from NVD, none failed), in 24 minutes (1,449 s), about 75 MB of memory and almost no CPU: the
time is NVD's rate limit. NVD answered busy (503) or slowly four times; each retry worked.
Imports go straight to the OpenCTI API, not the worker queue. Later passes look up only the
KEV CVEs added since, usually a handful a day.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `OPENCTI_URL` | `http://127.0.0.1:8080` | OpenCTI API |
| `OPENCTI_TOKEN_FILE` | — | its own token (step 1) |
| `NVD_API_KEY_FILE` | unset | NVD key file. By hand it may be left unset (NVD then allows 5 requests per 30 s, about 10x slower); the compose service always mounts `secrets/nvd_api_key`, so that file must exist |
| `NVD_KEV_INTERVAL_HOURS` | `24` | hours between passes (`deploy/.env`) |

NVD allows 50 requests per 30 s with a key; the client stays a little under that and retries
a busy NVD (403/429/5xx, or an unreadable answer) three times, 30 s apart. A CVE NVD does not
have, or one that keeps failing, is counted in the pass summary and asked again next pass.
Five failures in a row end the pass early (NVD down, or a wrong or revoked key: NVD answers
403) instead of retrying every CVE for hours. A KEV CVE that NVD has not scored yet (awaiting
analysis, or CVSS v4 only) is asked again each pass until it has a v3 or v2 score.
