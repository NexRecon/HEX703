# Setup — a new machine, step by step

Everything that is done by hand, in order: what the settings page cannot or must not do
(it needs the server's shell, OpenCTI's admin screens, or a secret typed by hand). Bash, from
the repo root, Ubuntu. Secrets are typed into their files on the server in an editor, never
into chat, a browser, a command line or the settings page.

Run only the steps for what you turn on. Details are in the linked docs.

## 1. Prepare the machine (once)

```bash
sudo apt install -y docker.io docker-compose-v2 git jq curl   # a fresh Ubuntu desktop lacks git
sudo systemctl enable --now docker
sysctl vm.max_map_count   # Elasticsearch needs 262144 or more; if lower:
echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/99-elasticsearch.conf && sudo sysctl --system
```

Docker runs with `sudo`; do not add your user to the `docker` group (it is root-equivalent).

The code, from the private repo (sign in once with a company GitHub account that can read it):

```bash
sudo apt install -y gh && gh auth login   # GitHub.com, HTTPS, log in with a browser
git clone https://github.com/HEX-TEAM703/HEX703.git ~/HEX703 && cd ~/HEX703
```

To update later, follow the deploy steps in [START-HERE.md](START-HERE.md), Working on the
production PC: review, fast-forward, then build and start the changed services under the stack
lock. A machine that must hold no
GitHub login can get `main` as a bundle from one that has the repo instead:
`git bundle create /tmp/hex703.bundle main`, copy it over with `scp`, then
`git clone -b main /tmp/hex703.bundle ~/HEX703` (update: `git pull /tmp/hex703.bundle main`).

## 2. First start

```bash
cp deploy/.env.example deploy/.env
sed -i "s/^HEX_UID=.*/HEX_UID=$(id -u)/" deploy/.env    # our images run as you (#87)
# prod PC only: the prod sizing column of deploy/.env (the defaults fit a 14 GB laptop)
sed -i -e 's/^ELASTIC_MEMORY_SIZE=.*/ELASTIC_MEMORY_SIZE=16g/' -e 's/^OPENCTI_NODE_MEMORY_MB=.*/OPENCTI_NODE_MEMORY_MB=8096/' -e 's/^WORKER_REPLICAS=.*/WORKER_REPLICAS=3/' deploy/.env
deploy/init-secrets.sh                                  # internal secrets (docs/SECRETS.md)
sudo docker compose -f deploy/docker-compose.yml up -d --wait --wait-timeout 600
grep APP__ADMIN__PASSWORD deploy/secrets/opencti.env    # admin password for the first sign-in
```

Sign in at <http://localhost:8080> with `OPENCTI_ADMIN_EMAIL` from `deploy/.env`
([runbook](runbook.md)).

## 3. Settings in `deploy/.env`

Non-secret settings, each explained in the file: `COMPOSE_PROFILES` lists what runs (add one
new connector at a time, after its user exists, step 4), sizing, first-import limits.
After pulling an update, list the lines the example gained and your copy lacks (compose
refuses to start until they are added):

```bash
diff <(grep -o '^[A-Z_]*=' deploy/.env.example | sort) <(grep -o '^[A-Z_]*=' deploy/.env | sort)
sudo docker compose -f deploy/docker-compose.yml up -d   # apply
```

## 4. Connector users (before turning a connector on)

Each connector gets its own OpenCTI user and token, never the admin token. Run its line before
adding it to `COMPOSE_PROFILES`, or it starts without a token and restarts in a loop.
Re-running is safe ([deploy/connector-user.sh](../deploy/connector-user.sh)).

```bash
for c in mitre kev epss cve otx virustotal ransomware datasets; do deploy/connector-user.sh --official $c; done
deploy/connector-user.sh --confidence 100 nvd-kev exploit-public
deploy/connector-user.sh --confidence 100 report-links
deploy/connector-user.sh alerting hex-alert sev:critical sev:high sev:medium
deploy/connector-user.sh monitor hex-alert sev:critical sev:high
deploy/connector-user.sh telegram telegram asset-match
deploy/connector-user.sh reporting && mkdir -p reports
```

## 5. API keys

From each provider's account, only for the connectors you turn on
([SECRETS.md](SECRETS.md), [connectors.md](connectors.md)):

```bash
(umask 077; nano deploy/secrets/cve.env)          # CVE_API_KEY=...
(umask 077; nano deploy/secrets/otx.env)          # ALIENVAULT_API_KEY=...
(umask 077; nano deploy/secrets/virustotal.env)   # VIRUSTOTAL_TOKEN=...
(umask 077; sed -n 's/^CVE_API_KEY=//p' deploy/secrets/cve.env > deploy/secrets/nvd_api_key)   # nvd-kev: same key
```

## 6. Telegram collector login

API id and hash of the company account: my.telegram.org > API development tools. The id goes
in `TELEGRAM_API_ID` in `deploy/.env`; the hash is a secret. The login runs with `uv`
(Python tooling, [CONTRIBUTING.md](../CONTRIBUTING.md)), needed for this step only:

```bash
command -v uv || { curl -LsSf https://astral.sh/uv/install.sh | sh && . "$HOME/.local/bin/env"; }   # puts uv on PATH now
printf 'CHANGE_ME' > deploy/secrets/telegram_api_hash && chmod 600 deploy/secrets/telegram_api_hash
nano deploy/secrets/telegram_api_hash   # the hash replaces CHANGE_ME
TELEGRAM_API_ID=<id> TELEGRAM_API_HASH_FILE=deploy/secrets/telegram_api_hash \
TELEGRAM_SESSION_FILE=deploy/secrets/telegram_session \
uv run python -m connector_telegram.login   # phone number, code, 2FA password
```

The session file is the account: whoever holds it can use it. Then list each chat in
OpenCTI: Arsenal > Channels, labelled `hex-telegram`
([connectors/telegram/README.md](../connectors/telegram/README.md)).

## 7. Live stream for alerting

In OpenCTI, as an admin: Data > Data sharing > Live streams > **Create Live Stream**. Name
**`hex703 alerting`** (exactly), no filters, started; in **Authorized members** add the user
`connector-alerting`. Alerting finds the stream by that name; once it runs, the stream's
Consumers column shows it ([services/alerting/README.md](../services/alerting/README.md)).

## 8. Who gets alerts, and the alert bot

The bot token file must exist before `alerting`, `monitor` or `settings` is in
`COMPOSE_PROFILES` (they mount it); the token may stay empty while no `telegram:` destination
is set. So must the Slack and e-mail files exist, empty while no `slack:` or `email:`
destination is set.
The LeakRadar key file must exist too (`settings` mounts it for its LeakRadar card); it may stay
empty while LeakRadar is not used.
The `deploy/upgrade/request` and `deploy/upgrade/state` folders must exist too (`settings` mounts
them for its Upgrade tab), and so must `deploy/backup/request` and `deploy/backup/state` (its Backups tab,
docs/runbook.md, Backup); the one-click update itself is switched on in docs/runbook.md, "One-click
update from the settings page".

```bash
install -m 600 /dev/null deploy/secrets/telegram_alerting_bot_token
for f in alert_slack_webhooks alert_smtp_password; do [ -e deploy/secrets/$f ] || install -m 600 /dev/null deploy/secrets/$f; done   # Slack, e-mail (#106)
[ -e deploy/secrets/leakradar_token ] || install -m 600 /dev/null deploy/secrets/leakradar_token
sudo install -d -m 755 -o root deploy/upgrade deploy/upgrade/state   # one-click update (#172): root's folders
sudo install -d -m 700 -o "$USER" deploy/upgrade/request          # the only folder the settings page writes
sudo install -d -m 755 -o root deploy/backup deploy/backup/state     # the Backups tab (#282): root's folders
sudo install -d -m 700 -o "$USER" deploy/backup/request           # what the Backups tab writes
cp deploy/alert-channels.env.example deploy/alerts/alert-channels.env
```

Add `alerting` and `settings` to `COMPOSE_PROFILES` and run
`sudo docker compose -f deploy/docker-compose.yml up -d`; the settings page is on
<http://127.0.0.1:8090>. Then, as an OpenCTI admin, in its **Setup** tab: add channels, replace the
bot token (from @BotFather), send a test, restart alerting and monitor
([services/settings/README.md](../services/settings/README.md)).

## 9. LeakRadar (leak alerts and dark web)

Only if the company uses LeakRadar ([connectors/leakradar/README.md](../connectors/leakradar/README.md)).
The key goes into the file from step 8 by hand, in an editor; LeakRadar points are money, and
nothing here spends them.

```bash
nano deploy/secrets/leakradar_token                      # the LeakRadar key, nothing else
deploy/connector-user.sh leakradar leakradar dark-web    # its user, and the leakradar and dark-web labels
deploy/connector-user.sh --official leakradar-darkweb    # Enrichment > LeakRadar dark web
```

Add `leakradar` to `COMPOSE_PROFILES` (it runs both LeakRadar services), run
`sudo docker compose -f deploy/docker-compose.yml up -d`, then restart `connector-leakradar`
from the settings page's Setup tab after a key change. On the Setup tab an admin also manages
the LeakRadar monitors. Who may search, see and unlock is set by OpenCTI groups
([admin-guide.md](admin-guide.md), People and rights); unlocking stays off while the daily
cap is 0, its default.

## 10. Stack monitor

Set `MONITOR_CHANNELS` in `deploy/.env` (channel names from step 8) and add `monitor` to
`COMPOSE_PROFILES`, then `sudo docker compose -f deploy/docker-compose.yml up -d`.
Test: stop one connector; within about 3 minutes `HEALTH ALERT` shows in
`sudo docker compose -f deploy/docker-compose.yml logs monitor` and in the settings page's
Health tab.

## 11. Alerts under OpenCTI's bell (once, by an admin)

One trigger on the analysts' group covers every member (OpenCTI's docs: Notifications, Trigger
management). As an OpenCTI admin: Settings > Security > Groups > the analysts' group, and on it
create a **live trigger**:

- Name `HEX703 alerts`; triggering on **Creation** only.
- Notifier **User interface**. Add "Default mailer" only once OpenCTI's own e-mail stays inside
  the company.
- Filters: **Entity type = Note** and **Label = hex-alert** (a Label filter, not a second Entity
  type filter).

Members see the trigger but cannot change it. New alerts then appear under each member's bell
icon, with a link. Check it with the next alert: it shows under the bell of a group member. A
user outside the group can create the same trigger for themselves: profile (top right) >
Notifications > Triggers > **Create a live trigger**, with the same settings.

## 12. Backups and maintenance

Install the nightly backup and retention timers: [runbook.md](runbook.md), Backup, Alerts
and Retention.

## 13. HTTPS (prepared, off by default, #20)

Today OpenCTI and the settings page listen on this machine only (`OPENCTI_BIND=127.0.0.1`); from elsewhere
they are reached through an SSH tunnel, which is encrypted. Turn this on when browsers on the network should
reach them directly.

1. **Certificate.** With a company certificate authority: ask it for a certificate for the server's name.
   Without one, on the owner's PC (never on the server), `openssl` installed:
   `deploy/make-certs.sh ~/hex703-ca hex703.company.example`. Choose a passphrase; keep `ca.key` off the server,
   with one offline copy (bring it back to renew). It may only sign for this name and names below it. The name must
   lead to the server: an entry in the company's DNS, or in every PC's hosts file.
2. **Trust it** (private authority only): install `ca.crt` as a trusted root on every PC, e.g. Ubuntu:
   `sudo cp ca.crt /usr/local/share/ca-certificates/hex703.crt && sudo update-ca-certificates`; Firefox
   and Chrome on Linux have their own store: Settings > Certificates > Authorities > Import. Windows: double-click,
   Install, Trusted Root.
3. **On the server**, copy `tls.crt` and `tls.key` over SSH, then:
   `install -m 600 tls.crt deploy/secrets/tls_cert && install -m 600 tls.key deploy/secrets/tls_key`, and delete
   the copies, also `tls.key` on the owner's PC.
4. **`deploy/.env`:** `TLS_NAME=hex703.company.example`, `TLS_BIND=` the server's address on the network,
   `OPENCTI_BASE_URL=https://hex703.company.example`, `SETTINGS_HOSTS=127.0.0.1,localhost,hex703.company.example`,
   `LEAKRADAR_REVEAL_URL=https://hex703.company.example:8444/leakradar/post`, and add `tls` to `COMPOSE_PROFILES`. Leave
   `OPENCTI_BIND=127.0.0.1`: then nothing is reachable from the network without TLS.
5. `sudo docker compose -f deploy/docker-compose.yml up -d` (OpenCTI restarts, a few minutes; after a later change
   of `deploy/Caddyfile` add `--force-recreate tls-proxy`). Test from a PC:
   `curl -I https://hex703.company.example` answers without `-k`; the settings page is on port 8444. Its cookies are
   marked Secure there. OpenCTI's is not: once nobody uses the plain `http://localhost` address any more, add
   `APP__HTTPS_CERT__COOKIE_SECURE=true` to `deploy/secrets/opencti.env` (not tried; sign-in over plain HTTP then
   stops).

Renew before 825 days: run `make-certs.sh` again in the same folder with the same name, steps 3 and 5 (add
`--force-recreate tls-proxy`). To turn it off, take `tls` out of `COMPOSE_PROFILES`, set `OPENCTI_BASE_URL`,
`SETTINGS_HOSTS` and `LEAKRADAR_REVEAL_URL` back, take `APP__HTTPS_CERT__COOKIE_SECURE` out again if you set it, and
`sudo docker compose -f deploy/docker-compose.yml --profile tls rm -sf tls-proxy`, then `up -d`.
After a visit over HTTPS a browser refuses plain HTTP for that host name, on every port, for 30 days (HSTS):
use a name that serves nothing else over plain HTTP. Links already stored in Reports keep the address they had.
