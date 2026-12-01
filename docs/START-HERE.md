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
| `services/settings` | Watchlist, Health; for admins Setup, Search, Leaked logins, Upgrade | Works; see #198 |
| `services/alerting` | Alerts on OpenCTI's live stream, sent to Telegram | Works; open bugs #190. Slack and email are not built (#106) |
| `services/reporting` | PDF reports in English and Arabic, from the command line | Works; open bugs #194 |
| `compat/` | Checks our OpenCTI API use against the pinned and the newest release | Works, weekly and on PRs that touch its paths (#205) |

Not built: asset scoring (#12), CVE alert rules (#31), TLS (#20), live job status (#184),
real Health monitoring (#185).

## Be careful with

- **LeakRadar points are money.** Unlocks spend them within the daily cap, after a confirm step
  (#187); a restore sets the cap back to 0 (#218). Changing the cap needs the owner's OK. Only `services/settings/src/service_settings/unlock.py` may spend.
- **Do not run a restore** on a machine that matters before #191 is done.
- **A one-click update runs `main` as root** on the server (#22, #192): review `deploy/**` with care.
- **Stored leak data holds real passwords** (D13). Never paste it, logs or screenshots anywhere.
- **Real secrets** are in `deploy/secrets/` (gitignored). Never open, print or commit them.
- API keys come from the repo owner, handed over by hand, never in chat, issues or PRs.

## Working on the production PC

Contributors the repo owner gave access to work on the production PC; no dev stack is needed, since
the tests use data built in code. Others work on their own machine ([CONTRIBUTING.md](../CONTRIBUTING.md))
and do not deploy.

| Folder | For |
|---|---|
| `~/work/HEX703` | your clone: branches, code, tests. Set `git config user.name` and `user.email` here. No `sudo` and no `docker compose` here: both folders are the same compose project, so it would change the live stack |
| `~/HEX703` | the live copy, for deploying only. Never edit, branch or commit in it: updates need it clean and on `main` |

On this PC skip CONTRIBUTING's `.env`, `init-secrets.sh` and stack steps, and leave its `sudo docker`
secret scan and the `deploy/test-*.sh` scripts to CI.

Deploy only code merged to `main` with green CI, with the repo owner's OK: for one deploy, or a standing
OK the owner gives a contributor directly (it covers every deploy, unless the owner limits it). Pulling is part of the deploy: root jobs (backup, retention,
update) run scripts from the live copy.

1. Look before pulling. `git status` must show `main` and no changed tracked files:

   ```bash
   cd ~/HEX703 && git status -sb && git fetch origin && git diff --stat HEAD origin/main
   git rev-parse origin/main            # the commit you review: <sha>
   git diff HEAD origin/main
   ```

   New `.env` keys, secrets or volumes, a compose change, or anything in `deploy/`: read every line, and
   without a standing OK ask the owner first. A person fills in secret values by hand.
2. Pull exactly that commit: `git merge --ff-only <sha>`. If it fails, stop.
3. Build and start only the affected services that are already running, under the lock the nightly
   backup and the one-click update use (not during a backup or restore run by hand). Never leave
   `<services>` empty: that means the whole stack.

   ```bash
   cd ~/HEX703
   sudo flock -w 1800 /run/hex703-stack.lock sh -c \
     'docker compose -f deploy/docker-compose.yml build <services> &&
      docker compose -f deploy/docker-compose.yml up -d --no-deps --wait --wait-timeout 300 <services>'
   ```

   - Two pairs share an image, so always name both: `alerting monitor`, and
     `connector-leakradar connector-leakradar-darkweb`.
   - `reporting` runs on demand: build it, never `up` it.
   - A change in `libs/`, `locales/` or `uv.lock` affects every service whose image copies it.
4. After a minute, `docker compose ps` must show them up and not restarting, and their logs no errors.
   Comment the result on the issue. If something fails, stop and fix it with a new PR; never edit the
   live copy or a container.

Only when the owner approves that exact action, even with a standing OK: restore, one-click update, an
OpenCTI version change, a version change of a data store (Elasticsearch, Redis, RabbitMQ, object storage),
renaming or moving a volume, deploying a retention change (settings or `retention.sh`),
`docker compose down`, deleting volumes, pruning, restarting the whole stack, deleting or bulk-editing
OpenCTI data, changing the points cap, unlocking logins.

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
