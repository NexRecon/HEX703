# Administrator guide

For the person who runs HEX703: an OpenCTI administrator with a shell on the server. It says
what to do and where; the details are in the linked docs. A new machine starts with
[setup.md](setup.md). Analysts have their own guide: [analyst-guide.md](analyst-guide.md).

## Every day

- **Health:** the settings page's Health tab (<http://127.0.0.1:8090/health>) shows what the
  stack monitor saw at its last check. A problem also sends a `HEALTH ALERT` to the monitor's
  channels ([services/alerting/README.md](../services/alerting/README.md)).
- **The nightly backup:** `journalctl -u hex703-backup -n 20`. A failed backup, restart or
  retention run sends one Telegram message from `deploy/alert.sh` ([runbook.md](runbook.md), Alerts).
- **Queues after turning on a source:** the Health tab's queue card. A first import can take
  hours ([connectors.md](connectors.md), Turn one on).

When something is wrong: [troubleshooting.md](troubleshooting.md).

## People and rights

Everyone signs in to OpenCTI with their own account; the settings page uses the same account
and has no users of its own ([services/settings/README.md](../services/settings/README.md)).

| To let someone | Do this in OpenCTI (Settings > Security) |
|---|---|
| sign in to the settings page with email and password | their role has **Allow basic auth usage** (`APIACCESS_USEBASICAUTH`); without it they use an API token |
| see the watchlist and Health | nothing more: every signed-in user may |
| search the dark web index (Search tab) | add them to the group `HEX703 Search` |
| see unlocked logins and full dark web posts | add them to `HEX703 Reveal` |
| unlock logins (spends LeakRadar points) | add them to `HEX703 Spend` and `HEX703 Reveal` |
| set the daily points cap | add them to `HEX703 Budget` |
| use Setup and Upgrade | make them an OpenCTI administrator |

Create the four `HEX703 ...` groups once, with exactly these names and no extra rights
(services/settings/README.md, Who may do what). Give the right to manage groups to
administrators only: whoever has it can add themselves to any group.

## Dashboards for analysts

Import the two dashboards and share them with the analysts' group:
[runbooks/threat-overview.md](runbooks/threat-overview.md) (it can be everyone's Home) and
[runbooks/cve-view.md](runbooks/cve-view.md) (with the three saved CVE filters). The
threat overview's tools panel links to the settings page; each link says which group it needs.

## What HEX703 watches, and who is told

- **Watchlist and alert rules:** the settings page, or labels in OpenCTI
  ([watchlist.md](watchlist.md)).
- **Channels and the alert bot:** the settings page's Setup tab; then restart alerting and
  monitor from the same tab.
- **Alerts under OpenCTI's bell:** one trigger on the analysts' group, created once by an admin
  ([setup.md](setup.md), step 11).

## LeakRadar

- **Points are money.** Only unlocks spend them, within the daily cap, which starts at 0.
  Change the cap only with the repo owner's OK. Every unlock is in the ledger
  (services/settings/README.md, Leaked logins tab).
- **Stored leak data holds real passwords** (D13). Never paste reports, logs or screenshots of
  it anywhere.
- Monitors (watches) are managed on the Setup tab; a monitor with auto-unlock cannot be
  turned on there.

## Changing the server

| Change | How |
|---|---|
| Deploy merged code | [START-HERE.md](START-HERE.md), Working on the production PC: review, fast-forward, build and start the affected services under the stack lock |
| Turn a connector on or off | [connectors.md](connectors.md), Turn one on |
| A new `.env` key | [setup.md](setup.md), step 3 |
| Upgrade OpenCTI | the settings page's Upgrade tab, or by hand ([runbook.md](runbook.md), Upgrade OpenCTI); only with the owner's OK |
| Restore a backup | [runbook.md](runbook.md), Restore; only with the owner's OK |
| Retention | [runbook.md](runbook.md), Retention; deploying a change needs the owner's OK |
| A secret | typed into its file by hand ([SECRETS.md](SECRETS.md)), or for the alert bot token and the LeakRadar key, on the settings page's Setup tab; never in chat, an issue or a command line |

[START-HERE.md](START-HERE.md) lists the actions that always need the owner's OK.

## Where data goes

[data-flow.md](data-flow.md): every source, where its data is kept, and what leaves the machine.
