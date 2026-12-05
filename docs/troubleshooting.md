# Troubleshooting

Symptom first, then what to check. Commands run from the repo root of the live copy
(`~/HEX703` on the production PC). Read only the service and the lines you need; never paste
logs that hold leak data or secrets anywhere. A fix to code or `deploy/` goes through a PR and
the deploy steps in [START-HERE.md](START-HERE.md); never edit the live copy or a container.

```bash
sudo docker compose -f deploy/docker-compose.yml ps -a                         # what runs, what restarts
sudo docker compose -f deploy/docker-compose.yml logs --tail 50 <service>     # one service's latest lines
```

## The stack

| Symptom | Check |
|---|---|
| Nothing starts; `secrets-check` is `Exited (1)` | a core secret file still holds `CHANGE_ME`; its log names the file ([SECRETS.md](SECRETS.md)) |
| Compose refuses to start after an update | `deploy/.env` lacks a new key: [setup.md](setup.md), step 3 |
| Elasticsearch restarts | `sysctl vm.max_map_count` must be 262144 or more ([setup.md](setup.md), step 1) |
| OpenCTI logs errors about `127.0.0.1:25` | OpenCTI's mailer is not set up; harmless while nobody uses e-mail notifications |
| A container `Restarting` right after it was added | a connector without its token file: run its `deploy/connector-user.sh` line ([setup.md](setup.md), step 4) |
| The stack is down in the morning | the nightly backup or its restart failed: `journalctl -u hex703-backup -n 30`; [runbook.md](runbook.md), Backup |

## Data

| Symptom | Check |
|---|---|
| A dashboard panel is empty | its source connector is off or has not run yet ([runbooks/threat-overview.md](runbooks/threat-overview.md), Needs) |
| New data arrives hours late | queues are full after a first import: the Health tab's queue card; add workers (`WORKER_REPLICAS`) or wait ([connectors.md](connectors.md), Turn one on) |
| A connector shows inactive in OpenCTI | its log; a key file with `CHANGE_ME` stops it at start |
| OpenCTI did not take some objects | the connector's log says "OpenCTI did not take N of M objects" with their types and ids |

## Alerts

| Symptom | Check |
|---|---|
| A watched term does not alert | the term needs an `alert:<channel>` label, and the channel must exist in `deploy/alerts/alert-channels.env` ([watchlist.md](watchlist.md)) |
| No message in Telegram | Setup tab > Test message: it names each Telegram, Slack or e-mail send that failed, and why. After changing channels or the token, restart alerting and monitor from the Setup tab |
| Alerting log says "no live stream named 'hex703 alerting' for this user" | the live stream named `hex703 alerting` is missing or not shared with `connector-alerting` ([setup.md](setup.md), step 7) |
| Nothing under OpenCTI's bell | the user is not in the group that has the `HEX703 alerts` trigger, and has no trigger of their own ([setup.md](setup.md), step 11) |

## The settings page

| Symptom | Check |
|---|---|
| "OpenCTI did not accept these credentials" with the right password | the user's role lacks **Allow basic auth usage**; add it, or sign in with an API token ([services/settings/README.md](../services/settings/README.md)) |
| Sign-in says OpenCTI cannot be reached | OpenCTI is down or starting: `ps` above |
| A tab or link answers "not found" | the user is not in the group that tab needs ([admin-guide.md](admin-guide.md), People and rights) |
| Health says the monitor may have stopped | `monitor` is not running or not in `COMPOSE_PROFILES` |
| Unlocking is refused although points are left | the daily cap is reached or still 0, or a ledger line could not be read (Leaked logins tab); changing the cap needs the owner's OK |

## Still stuck

Open an issue with the symptom, the service and the time, never logs with data or secrets
in it, and label it with its lane.
