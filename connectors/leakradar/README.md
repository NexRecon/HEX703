# connector-leakradar

Pulls what LeakRadar found for our monitors (notification runs and their items), maps each
finding to an OpenCTI Report with its observables, and imports it.

**It never spends LeakRadar points.** The client sends only GET requests, only to
`/notifications`, `/notification_runs` and `/notification_runs/<id>/items`, and refuses any
`unlock` parameter before a request is built (`tests/test_client.py` proves it). There is no
unlock call to reach. LeakRadar itself can still spend points when a monitor has
`auto_unlock` on; every run warns about each one, so turn it off in LeakRadar unless you
mean it.

## Status

| Step | Issue |
|---|---|
| Free-read client and dry run | #10 |
| Map records to STIX 2.1 and send to OpenCTI | #11 |
| Score against the watchlist, redact secrets | #12 (this) |
| Opt-in point spending (D13) | #56 |

## What lands in OpenCTI

One Report per finding, authored by the organization "LeakRadar", labelled `leakradar`,
`dataset:<name>` and `locked`/`unlocked` (plus `category:<name>` for credentials):

| LeakRadar item | Observables in the Report |
|---|---|
| credential (stealer logs, combolists, databases) | the URL it opens, that URL's host (domain or IP), the account (email or user account) |
| raw file hit | the monitored value (domain, email or IP, typed by its look) and the leaked file's name |

The password is never mapped. Ids are deterministic, so running again updates the same
objects instead of adding new ones. No Indicators are created: the observables are our own
assets, not something to detect.

## Score

Each finding is scored 0-100 against the watchlist kept in OpenCTI (docs/watchlist.md):

    score = (severity weight x relevance + tag modifiers, capped at +/-12) x (0.6 + 0.4 x confidence)

| Part | Values |
|---|---|
| severity | credential: employees `high`, customers/third parties `medium`, unlocked with a weak password `critical`; raw file hit: from the file name (`All Passwords.txt` `high`, `System Info.txt` `medium`, unknown `medium`) |
| weight | info 0, low 20, medium 45, high 70, critical 90 |
| relevance | the strongest watchlist hit: domain or email 1.0, person/organization/product/tool name 0.7, keyword 0.6, nothing of ours 0.35 |
| tags | employees +12, third parties +2, customers -12, locked -3, credential-leak +10, infostealer +10, initial-access +12, carding +6 |

Observables carry the score (`x_opencti_score`); the Report gets `risk:<level>`,
`severity:<level>`, `asset-match` when the watchlist matched, and the reasons in its
description. The watchlist is read whenever `OPENCTI_TOKEN_FILE` is set, also in a dry run;
without it nothing can match.

## Secrets

Items are redacted the moment they arrive (`redact.py`, applied in `client.run_items`):
passwords, tokens, cookies, card data and raw leaked lines become `[redacted]`, so mapping,
logs and errors never hold them. Tests prove no password reaches the bundle, logs or errors.

## Setup

The key goes in its own file, filled in by hand (docs/SECRETS.md):

```bash
printf 'CHANGE_ME' > deploy/secrets/leakradar_token && chmod 600 deploy/secrets/leakradar_token
# now replace CHANGE_ME with the key in an editor; never paste it into chat or a command line
```

## Run

```bash
# dry run (default): map the newest runs, log one line per run, send nothing
LEAKRADAR_TOKEN_FILE=deploy/secrets/leakradar_token uv run python -m connector_leakradar

# import into OpenCTI; the token file holds an OpenCTI API token, the raw value only
LEAKRADAR_DRY_RUN=false OPENCTI_TOKEN_FILE=<file> \
  LEAKRADAR_TOKEN_FILE=deploy/secrets/leakradar_token uv run python -m connector_leakradar
```

A run whose items cannot be mapped (for example a raw file hit whose monitor is unknown) is
logged and skipped, and the exit code is 1; the next run tries it again.

| Setting | Default | Meaning |
|---|---|---|
| `LEAKRADAR_TOKEN_FILE` | — | path to the LeakRadar key file; a `CHANGE_ME` value is refused |
| `LEAKRADAR_RUNS` | `20` | how many of the newest runs to read |
| `LEAKRADAR_DRY_RUN` | `true` | `false` imports into OpenCTI |
| `OPENCTI_URL` | `http://127.0.0.1:8080` | OpenCTI to import into |
| `OPENCTI_TOKEN_FILE` | — | path to an OpenCTI API token file; needed to import and to read the watchlist |
