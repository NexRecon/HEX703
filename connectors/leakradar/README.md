# connector-leakradar

Pulls what LeakRadar found for our monitors (notification runs and their items).

**It never spends LeakRadar points.** The client sends only GET requests, only to
`/notifications`, `/notification_runs` and `/notification_runs/<id>/items`, and refuses any
`unlock` parameter before a request is built (`tests/test_client.py` proves it). There is no
unlock call to reach. LeakRadar itself can still spend points when a monitor has
`auto_unlock` on; the dry run warns about each one, so turn it off in LeakRadar unless you
mean it.

## Status

| Step | Issue |
|---|---|
| Free-read client and dry run | #10 (this) |
| Map records to STIX 2.1 and send to OpenCTI | #11 |
| Score against the watchlist, redact secrets | #12 |

## Setup

The key goes in its own file, filled in by hand (docs/SECRETS.md):

```bash
printf 'CHANGE_ME' > deploy/secrets/leakradar_token && chmod 600 deploy/secrets/leakradar_token
# now replace CHANGE_ME with the key in an editor; never paste it into chat or a command line
```

## Dry run

Reads the newest notification runs and logs one line per run; sends nothing anywhere.

```bash
LEAKRADAR_TOKEN_FILE=deploy/secrets/leakradar_token uv run python -m connector_leakradar
```

| Setting | Default | Meaning |
|---|---|---|
| `LEAKRADAR_TOKEN_FILE` | — | path to the key file; a `CHANGE_ME` value is refused |
| `LEAKRADAR_RUNS` | `20` | how many of the newest runs to read |
