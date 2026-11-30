# Start here

For a new contributor (human or AI agent). State as of 2026-11-30; live status is on the
**HEX703** project board.

## Read, in this order

1. [AGENTS.md](../AGENTS.md): the rules. A PR that breaks one is not merged.
2. [ARCHITECTURE.md](ARCHITECTURE.md): the parts and the lanes.
3. [DECISIONS.md](DECISIONS.md): why; D9 (watchlist), D10 (collection), D11 (secrets), D12
   (versions) and D13 (LeakRadar points and stored passwords) matter most.
4. [CONTRIBUTING.md](../CONTRIBUTING.md): set up your machine and the daily flow.
5. The README of the folder you work in (`connectors/<name>/`, `services/<name>/`).

## What exists

| Part | What it does | State |
|---|---|---|
| OpenCTI core, `deploy/` | Pinned stack, backup, restore, retention, one-click update | Works; open bugs #191, #192 |
| Official connectors | MITRE, CISA KEV, EPSS, CVE, OTX, VirusTotal, ransomware, datasets | Works |
| `connectors/leakradar` | Leak alerts, dark web posts, Enrichment > LeakRadar dark web | Works; open bugs #188, #201 |
| `connectors/telegram` | Text of listed chats that match the watchlist | Works; open bugs #199 |
| `connectors/nvd-kev`, `connectors/report-links` | CVE details; links CVEs and countries named in RSS reports | Works; open bugs #200 |
| `services/settings` | Watchlist, Health; for admins Setup, Search, Leaked logins, Upgrade | Works; see #187 and #198 |
| `services/alerting` | Alerts on OpenCTI's live stream, sent to Telegram | Works; open bugs #190. Slack and email are not built (#106) |
| `services/reporting` | PDF reports in English and Arabic, from the command line | Works; open bugs #194 |
| `compat/` | Checks our OpenCTI API use against the pinned and the newest release | Works, weekly and on PRs that touch its paths (#205) |

Not built: asset scoring (#12), CVE alert rules (#31), TLS (#20), live job status (#184),
real Health monitoring (#185).

## Be careful with

- **LeakRadar points are money.** Keep the daily cap at 0 until #187 is done: one click spends, and
  the cap can be passed. Only `services/settings/src/service_settings/unlock.py` may spend.
- **Do not run a restore** on a machine that matters before #191 is done.
- **A one-click update runs `main` as root** on the server (#22, #192): review `deploy/**` with care.
- **Stored leak data holds real passwords** (D13). Never paste it, logs or screenshots anywhere.
- **Real secrets** are in `deploy/secrets/` (gitignored). Never open, print or commit them.
- You do not need access to the production PC. Ask the repo owner for API keys; they are handed
  over by hand, never in chat, issues or PRs.

## What to work on

[#210](https://github.com/HEX-TEAM703/HEX703/issues/210) lists every finding of the 2026-11-30
review. Take the labels in order: `priority:H`, then `priority:M`, then `priority:L`. The first picks below
may break that order, so a newcomer can start small.

| Good first picks | Why |
|---|---|
| #188 malformed links (H) | small, mostly one function, clear tests |
| #194 PDF markings (H) | one service, visible result |
| #200 NVD incomplete passes (M) | small; two connectors, so one PR each |
| #183 save progress (M) | one service, visible result; read #184 first |

Leave `needs-decision` issues until the owner decides. One issue, one branch, one PR, one lane.
