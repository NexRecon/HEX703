# Runbook — run the stack

Bash, from the repo root, Ubuntu. Every command below was run on the dev laptop on
2026-11-15 from a fresh clone of `main` (OpenCTI `7.261109.0`): healthy in about a minute.
The prod PC follows the same steps when the owner gives access; only `deploy/.env` sizing differs.

## Once per machine

```bash
sudo apt install -y docker.io docker-compose-v2 git jq curl   # jq: backup scripts; Docker runs with sudo
sysctl vm.max_map_count                           # Elasticsearch needs >= 262144
# if lower: echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/99-elasticsearch.conf && sudo sysctl --system
```

Docker runs with `sudo`; do not add your user to the `docker` group (it is root-equivalent).
Free RAM before starting on the 14 GB laptop: the lean profile needs about 5 GB.

## First start

```bash
cp deploy/.env.example deploy/.env   # non-secret settings; on prod set the prod sizing column
sed -i "s/^HEX_UID=.*/HEX_UID=$(id -u)/" deploy/.env   # our images run as you (#87)
deploy/init-secrets.sh               # generates deploy/secrets/ (docs/SECRETS.md)
sudo docker compose -f deploy/docker-compose.yml up -d --wait --wait-timeout 600
sudo docker compose -f deploy/docker-compose.yml ps -a
```

Expected: `elasticsearch`, `minio`, `opencti`, `rabbitmq`, `redis` are `(healthy)`, `worker`
is `Up`, and `secrets-check` is `Exited (0)`. `Exited (1)` from `secrets-check` means a
core secret file (`deploy/secrets/*.env`) still holds a `CHANGE_ME` placeholder; it prints
which file. Unfilled connector keys do not stop the stack.

## Log in

Open <http://localhost:8080> on the same machine (the UI listens on 127.0.0.1 only).
Email: `OPENCTI_ADMIN_EMAIL` in `deploy/.env`. Password:

```bash
grep APP__ADMIN__PASSWORD deploy/secrets/opencti.env
```

## Daily use

```bash
sudo docker compose -f deploy/docker-compose.yml stop           # stop, keep all data
sudo docker compose -f deploy/docker-compose.yml up -d --wait   # start again
sudo docker compose -f deploy/docker-compose.yml logs -f --tail 100 opencti worker
```

## Backup

`deploy/backup.sh` stops the stack, archives every data volume (of every profile, active or
not; a volume never created is skipped) plus `deploy/.env`, `deploy/secrets/` and
`deploy/alerts/` (who gets alerts) into `<BACKUP_DIR>/<UTC time>/`, restarts what was running
and keeps the newest `BACKUP_KEEP`. The stack is down for about a minute. It takes
`/run/hex703-stack.lock` (shared with deploys and the one-click update) and exits non-zero on any
failure, also when the restart fails or docker cannot list what runs (#191). A backup holds the secrets
(the data is encrypted with `APP__ENCRYPTION_KEY`), so it is `700`/`600`; keep it private.
Settings: `BACKUP_ENABLED` (off: no backup at all, and no one-click update), `BACKUP_DIR` in
`deploy/.env`. When it runs, on which days and how many stay are set by an admin in the settings
page's **Backups** tab (#282), which also has **Back up now** and lists the backups kept. Until it is
saved there: every day at 03:30 (server time), keeping `BACKUP_KEEP`. Backing up on fewer days than every day? Raise
`MONITOR_BACKUP_MAX_HOURS` (Health calls an older backup a problem) to the longest gap plus a few hours.

The page only writes a request in `deploy/backup/request/`; the root job `deploy/backup-job.sh`
takes it, keeps the schedule in `deploy/backup/state/` (root-owned; the page reads it) and starts
`hex703-backup.service`. A timer asks it each minute whether a backup is due; a backup missed while
the PC was off runs once it is on again, that day. Install once (it replaces the old fixed
`hex703-backup.timer`):

```bash
sudo deploy/backup.sh                                  # one backup now, by hand
sudo install -d -m 755 -o root deploy/backup deploy/backup/state   # root's: schedule, status, list
sudo install -d -m 700 -o "$USER" deploy/backup/request   # the only folder the settings page writes
for u in hex703-backup.service hex703-backup-tick.service hex703-backup-tick.timer hex703-backup-request.service hex703-backup-request.path; do
  sed "s|@REPO@|$PWD|" deploy/systemd/$u | sudo tee /etc/systemd/system/$u >/dev/null
done
sudo systemctl disable --now hex703-backup.timer 2>/dev/null; sudo rm -f /etc/systemd/system/hex703-backup.timer
sudo systemctl daemon-reload && sudo systemctl enable --now hex703-backup-tick.timer hex703-backup-request.path
cat deploy/backup/state/schedule.json                  # the schedule (none yet: daily 03:30)
```

After updating `deploy/systemd/`, re-run the install commands above and in Alerts.

## Alerts

If the nightly backup, the restart after it or retention fails, systemd runs
`deploy/alert.sh`, which sends one Telegram message: the unit name and the time, never logs
or data. Without it a failed restart leaves the stack down with nobody told.

1. In Telegram, create a bot with @BotFather and copy its token. Add the bot to the team
   chat (or open a chat with it) and send it any message.
2. Put the token in the secrets file by hand (an editor, not chat):
   `install -m 600 /dev/null deploy/secrets/telegram_alert_token && nano deploy/secrets/telegram_alert_token`
3. Find the chat id (the token stays out of the command line and browser history), then set
   `TELEGRAM_ALERT_CHAT_ID=<id>` in `deploy/.env` (a group id starts with `-`):
   `printf 'url = "https://api.telegram.org/bot%s/getUpdates"\n' "$(cat deploy/secrets/telegram_alert_token)" | curl -sK - | jq '.result[].message.chat | {id, title}'`
4. Install the alert unit and test it:

```bash
sed "s|@REPO@|$PWD|" deploy/systemd/hex703-alert@.service | sudo tee /etc/systemd/system/hex703-alert@.service >/dev/null
sudo systemctl daemon-reload
sudo deploy/alert.sh --test                           # the chat gets a test message
journalctl -u 'hex703-alert@*' -n 20                  # why an alert was not sent
```

To pause automatic backups switch them off in the Backups tab (`BACKUP_ENABLED=false` stops every backup); for the NAS set `BACKUP_DIR=/mnt/<nas>/hex703`.

## Restore

Replaces **all** stack data with the backup and starts the stack. Only with the repo owner's OK
for that restore (docs/START-HERE.md):

```bash
sudo ls backups/                                       # pick one
grep '^OPENCTI_VERSION=' backups/<UTC time>/env        # restore refuses another release:
#   set the same OPENCTI_VERSION in deploy/.env and build the images first
sudo deploy/restore.sh backups/<UTC time> --yes
sudo docker compose -f deploy/docker-compose.yml up -d --wait --wait-timeout 600
```

Restore takes `/run/hex703-stack.lock`, refuses a backup of another OpenCTI release, and stops,
changing no data, if the stack cannot be stopped. It restores the volumes of inactive profiles
too (creating them as compose would; one the backup does not hold is left as it is), and
`deploy/alerts/`: a changed file there is kept as
`<name>.before-restore` (#191). It also sets the LeakRadar daily cap to 0 (spending off): the
restored ledger may not know points spent after the backup, so an admin sets the cap again in
Settings > Leaked logins (#218).

**On a new machine.** Never while the old one runs, unless the new one has no network at all: `restore.sh`
starts the stack, both would use the same Telegram session (Telegram then ends it) and the same keys, and
every alert would go out twice. Then:

1. "Once per machine" above (docker, compose, jq, curl, `vm.max_map_count`), as a user with the **same
   uid** as on the old machine (`HEX_UID` in the backup's `env`, usually 1000): secrets and the add-ons'
   state keep their owner's number. With another uid, change the owner of `deploy/secrets`, `deploy/alerts`
   and of the files in the add-ons' state volumes too.
2. Copy one backup into `backups/` with its owners and modes: as root, `rsync -a --numeric-ids` or `tar`,
   never a plain `scp`.
3. Check out a commit of this repository with the backup's OpenCTI version (`OPENCTI_VERSION` in its `env` and
   in `deploy/.env.example`). A newer compose file may need `.env` keys the backup lacks: docs/setup.md, 3.

```bash
sudo cp backups/<UTC time>/env deploy/.env && sudo chown "$USER" deploy/.env
nano deploy/.env                                          # ELASTIC_MEMORY_SIZE: about a quarter of the memory
sudo install -d -m 755 -o root deploy/upgrade deploy/upgrade/state
sudo install -d -m 700 -o "$USER" deploy/upgrade/request
mkdir -p reports                                          # the PDFs; not in the backup
sudo docker compose -f deploy/docker-compose.yml build    # not tried: the images were loaded (docker save, load)
sudo deploy/restore.sh backups/<UTC time> --yes
sudo docker compose -f deploy/docker-compose.yml up -d --wait --wait-timeout 600
```

Then install the systemd units again (Backup, Alerts, One-click update), or the machine makes no backups.

Tried: backup `20261201T181327Z`, 2.1 GB, onto an empty virtual machine (Ubuntu 24.04, 12 CPUs, 20 GB
memory, 4 GB for Elasticsearch, no network; the images loaded). The restore took **104 s** and the stack
was healthy **135 s** after its start; a second time, from nothing, 103 s and 133 s. All 26 containers
ran, Elasticsearch was green, and 519 of 519 LeakRadar Reports equalled the live ones read just before the
backup, field by field. It found #263 (fixed). The same data on prod's hardware was not tried, nor a
failed disk: the virtual machine ran on the production PC.

On a new machine (empty or missing `deploy/secrets/`) the backup's secrets are copied in. If
`deploy/secrets/` holds different secrets, restore refuses: move it aside first
(`sudo mv deploy/secrets deploy/secrets.old`), restore, and delete the old copy once it works.

Every compose volume is in the backup, including the Telegram collector's `telegramstate` (the
newest message id read per chat), so after a restore it continues from where the backup was.
Each backup lists its volumes (`volumes`); restore refuses, changing nothing, when one of them
has no archive (e.g. a copy to another machine that was cut short), or when the list itself
looks damaged. A volume added to the stack
after the backup was made is emptied and named in a note. For backups made before that list
existed (before 2026-11-17), only `telegramstate` may be missing. After it is emptied, the
collector re-reads the newest `TELEGRAM_FIRST_RUN_MESSAGES` per chat, which updates the same
Reports. Unfinished backups (`.partial-*`) are refused.

## Retention

Switches in `deploy/.env` (days, `0` = off). OpenCTI's own retention rules do the deleting,
so `deploy/retention.sh` only sets the rules named `hex703 <scope>` and prunes Docker temp
files. It runs after each nightly backup; run it by hand after changing a switch.

| Switch | Removes | Default |
|---|---|---|
| `RETENTION_DATA_DAYS` + `RETENTION_DATA_TYPES` | intel older than N days, only the listed types | off |
| `RETENTION_FILES_DAYS` | imported files | off |
| `RETENTION_TEMP_DAYS` | abandoned import workbenches, unused Docker images and build cache | 7 |
| `RETENTION_HISTORY_DAYS` | change history | off |

**Keep-list:** objects labelled `hex-keep` (anything you want to keep) or `hex-watch` (the
watchlist, D9) are never deleted. Add the label in the OpenCTI UI.

```bash
sudo deploy/retention.sh --plan      # what the switches ask for (no changes)
sudo deploy/retention.sh --dry-run   # plus how many objects each rule would delete now
sudo deploy/retention.sh             # apply
```

Container logs are capped at 3 x 50 MB per service in `deploy/docker-compose.yml`; backups
are capped by `BACKUP_KEEP`.

## Upgrade OpenCTI (D12)

Only after the compat check passes against the new release (M3) and a backup exists (#7):

```bash
sed -i 's/^OPENCTI_VERSION=.*/OPENCTI_VERSION=<new release>/' deploy/.env
sudo docker compose -f deploy/docker-compose.yml pull     # an error for hex703/* is expected: our images are built here
sudo docker compose -f deploy/docker-compose.yml build    # our images, on the new pycti; before up, or two services building one image race
sudo docker compose -f deploy/docker-compose.yml up -d --wait --wait-timeout 600
```

Before and after, list what we set up inside OpenCTI and compare (`deploy/inventory.sh`, #165):

```bash
sudo deploy/inventory.sh save backups/inventory-before.json      # before the backup and the bump
# ... backup, bump, pull, build, up (above) ...
sudo deploy/inventory.sh compare backups/inventory-before.json   # after: exit 1 if anything was lost
```

It lists dashboards (name, widget count, manifest checksum), labels, users and their groups,
groups and their Home dashboard, roles, connectors, live streams, retention rules and
notification triggers, and counts reports, notes, vulnerabilities, intrusion sets, malware,
indicators and our labels. `removed` lines and `shrank` counts are problems (exit 1; exit 2 means the check could not
run). A count can also shrink because a retention rule deleted old data on purpose
(`deploy/retention.sh`); read it before calling it a loss. `added` and `grew`
are new data arriving and are fine. A dashboard edited between the two runs shows as one
`removed` and one `added` line. The file lists user e-mails, so it is written 600. Settings > **Upgrade** tab > **Upgrade check** has the same
check as two buttons (#167). Done for 7.261127.0 (#157): nothing changed but
the version.

### One-click update from the settings page (#170)

The settings page's **Upgrade** tab writes a request file, and a root job on the server
(`deploy/upgrade.sh`) does the work. Root never writes where the page can, and moves the request out of the page's folder before
reading it, so a planted symlink or pipe is refused. The page can only ask for `check` or for the newest **signed HEX703 release** (#228, "Signed
releases" below), never for `main`. The release also sets OpenCTI's version (`OPENCTI_VERSION` in its
`deploy/.env.example`, which CI's compat check passed and our add-ons are pinned to); a newer OpenCTI
on Docker Hub needs that version-bump PR first (as #157). Install once:

```bash
sudo install -d -m 755 -o root deploy/upgrade deploy/upgrade/state   # root's: status.json, upgrade.log
sudo install -d -m 700 -o "$USER" deploy/upgrade/request   # the only folder the settings page writes
for u in hex703-upgrade.path hex703-upgrade.service hex703-upgrade-check.service hex703-upgrade-check.timer; do
  sed "s|@REPO@|$PWD|" deploy/systemd/$u | sudo tee /etc/systemd/system/$u >/dev/null
done
sudo systemctl daemon-reload && sudo systemctl enable --now hex703-upgrade.path hex703-upgrade-check.timer
sudo systemctl start hex703-upgrade-check.service   # first check now
```

`deploy/upgrade.sh upgrade <release>` runs these steps in order, each one shown in the tab and logged in
`deploy/upgrade/state/upgrade.log`:
1. take the release's commit (as the deploy user);
2. inventory save;
3. backup (the stack is down for a few minutes);
4. pull images and build ours, for the new version;
5. set `OPENCTI_VERSION` (only now: a failed build leaves `.env` as it was);
6. start the stack;
7. inventory compare: a loss is a **failed** update, shown in the tab (#192).

It refuses any release but the newest one signed by a trusted key, a release that is not newer than
the installed code, and one with an older OpenCTI than the running one. A release that keeps the
same OpenCTI runs the same steps. It also refuses, before changing anything, when backups are off (`BACKUP_ENABLED=false`) or when
`deploy/.env` lacks a key the release's `docker-compose.yml` requires (`${KEY:?}`); the tab names
the key, which you add from `deploy/.env.example` before updating again (#192).
It takes exactly the commit that was signed, takes `/run/hex703-stack.lock` (the nightly backup takes it
too, so neither stops the stack under the other), and marks a run killed mid-way as interrupted. It
never rolls back on its own. If a step fails, the tab shows which one, and after the cause is fixed the
same release can be run again (it is compared with the inventory saved before its first run). If
you finished it by hand instead, or that inventory is gone, compare by hand and remove
`deploy/upgrade/state/unfinished`. To go back, restore the
backup it made: `sudo deploy/restore.sh backups/<time> --yes` with `OPENCTI_VERSION` set back.
The same job runs by hand: `sudo deploy/upgrade.sh check`, `sudo deploy/upgrade.sh upgrade <release>`.

### Signed releases (#228)

The one-click update runs as root, so it installs only what the release key signed: a git tag
`release/<year.month.day>` (`.2`, `.3` for more on one day) on a commit of `main`.

| What | Where | Who |
|---|---|---|
| Private key | the release maker's own PC, `~/.ssh/hex703_release`, with a passphrase; one copy offline (a USB stick or a password manager) | the repo owner only; never on the server, in git, chat or an issue |
| Public key | the server, `/etc/hex703/release_signers`, root's | anyone may read it |

**Make the key (once, on the release maker's PC).** It asks for a passphrase; choose a long one.

```bash
ssh-keygen -t ed25519 -C hex703-release -f ~/.ssh/hex703_release
ssh-keygen -lf ~/.ssh/hex703_release.pub     # the fingerprint: note it down
cat ~/.ssh/hex703_release.pub                # the public key: one line, not secret
```

**Trust it (once, on the server).** Paste the public key line where it says so:

```bash
sudo install -d -m 755 -o root -g root /etc/hex703
echo 'hex703-release namespaces="git" PASTE-THE-PUBLIC-KEY-LINE' | sudo tee /etc/hex703/release_signers
sudo chmod 644 /etc/hex703/release_signers
awk '{print $3, $4}' /etc/hex703/release_signers | ssh-keygen -lf -   # must show the fingerprint noted down
```

**Make a release (release maker's PC, in a clone of this repository;** `gh` signed in, git name and
e-mail set**).** It shows what changed since the last release, above all in `deploy/`; read it, because the
server runs it as root. It signs `main` as it is on GitHub, only when all its CI checks passed and you
typed `yes`, and asks for the passphrase:

```bash
deploy/release.sh
```

Then, in Settings > Upgrade: **Check for updates**, and **Update now**. A tag that is not signed by a
trusted key, was moved, or is a copy of another tag is refused and named in
`sudo journalctl -u hex703-upgrade-check -u hex703-upgrade`.

**The key is lost** (no copy left). Nothing stops working; only new releases cannot be signed. Make a
new key as above, and on the server trust it as above: that replaces the whole file, so a second
person's line must be added again. Releases already installed need nothing.

**The key may be stolen.** On the server, first trust nobody, so no release can be installed:
`sudo mv /etc/hex703/release_signers /etc/hex703/release_signers.old`. Then make a new key, trust it
as above, and look for releases you did not make: `git ls-remote --tags origin 'release/*'`.

**A second person** may sign too: one more line in the file (`sudo tee -a`, not `sudo tee`). To stop trusting someone, remove their line.

## Known

- `-lts` image tags need a paid license (`LTS_REQUIRED_ACTIVATION`); use regular releases (D12).
- `sudo docker compose ... down -v` deletes all OpenCTI data. Do not use it on a stack you keep.
