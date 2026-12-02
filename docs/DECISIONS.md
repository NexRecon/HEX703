# Decisions

Short records of choices that shape the code. Newest last. To change one, open an
issue labelled `needs-decision`; the owner adds a new entry that supersedes the old.

## D1 — Official OpenCTI, unmodified, as the core (2026-11-15)
**Decision:** run the official OpenCTI images without any change; build our features as
add-ons through the API and connector SDK. **Why:** OpenCTI releases weekly; a modified
core turns every release into a merge. The previous project (HEX-PLATFORM-703) froze on
6.2.18 because of one core patch. **Consequence:** features that need OpenCTI's internals
are redesigned as connectors/services or dropped.

## D2 — Python 3.12 + pycti for every add-on (2026-11-15)
**Decision:** connectors and services are Python 3.12 using `pycti`, OpenCTI's official
SDK. **Why:** every official connector uses it; proven code from the previous project
(LeakRadar client, scoring, redaction, tests) is Python and can be ported.

## D3 — Start lean: OpenCTI's own stack only (2026-11-15)
**Decision:** the stack starts as OpenCTI + its dependencies (Elasticsearch, Redis,
RabbitMQ, S3 storage) + our add-ons. MISP, NiFi, Kibana, Wazuh and MongoDB are not
included. **Why:** OpenCTI already stores, searches and visualises intelligence; each
extra system costs memory, upgrades and attack surface. A component comes back only
through a roadmap issue that shows the need.

## D4 — Prod on OpenCTI LTS; CI also tests the newest release (2026-11-15) — superseded by D12
**Why:** LTS gives stable official updates; testing the newest release shows breaking
changes early.

## D5 — Community Edition only (2026-11-15)
**Why:** OpenCTI Community Edition is Apache-2.0; Enterprise Edition features use a
separate commercial license.

## D6 — English code, bilingual product (2026-11-15)
**Decision:** code and docs in English; user-facing text in `locales/en.json` and
`locales/ar.json`, English default. **Why:** one codebase readable by the whole team, with
Arabic delivered as a language, not as code.

## D7 — Private repo, private deployment, Ubuntu only (2026-11-15)

## D8 — Previous repos are read-only references (2026-11-15)
`HEX-TEAM703/hex-platform` and `HEX-TEAM703/HEX-PLATFORM-703` are not developed further.
Proven pieces are ported one at a time, each through its own issue and review.

## D9 — The watchlist and alert rules live in OpenCTI (2026-11-15)
**Decision:** watchlist terms (domains, emails, people, organizations, tools, products,
free-text keywords) are normal OpenCTI objects labelled `hex-watch`; alert rules are
further labels on them. Connectors and services read them through the API.
**Why:** the owner, analysts and developers edit them in a UI they already use, without a
deploy; no settings app to build; the asset list stays out of git. **Consequence:** a
dedicated settings page is built only if editing in OpenCTI proves too hard, and it
writes the same labels.

## D10 — No collector of our own and no file download without a security review (2026-11-15)
**Decision:** sources that already crawl (LeakRadar, ransomware leak-site trackers,
official connectors) come first. A crawler of our own, or downloading files posted in
Telegram groups, needs a written security review first and then ships behind a switch,
off by default. The Telegram collector reads text only and links back to each message.
**Why:** security is the priority; crawling and stored dumps bring malware, legal
exposure for leaked personal data, and constant upkeep onto the prod PC.

## D11 — One secret per file (2026-11-15)
**Decision:** each secret (API keys, tokens, Telegram session, OpenCTI admin password)
is its own gitignored file under `deploy/secrets/`, created with a placeholder and filled
in by hand; `docs/SECRETS.md` lists every path, its user and where to get it. Our code
reads `<NAME>_FILE`; services refuse to start while a placeholder remains. Images that
only read environment variables get a per-service gitignored env file.
**Why:** secrets stay out of `docker inspect`, environment dumps and logs, and each one
can be rotated alone. Secrets never pass through chat or issue text.

## D12 — Pin an exact OpenCTI release; no LTS (2026-11-15, supersedes D4)
**Decision:** run an exact regular OpenCTI release (`7.YYMMDD.N`) set in one place,
`OPENCTI_VERSION` in `deploy/.env`. Upgrade on purpose: bump the value once the `compat/`
check passes against the new release. **Why:** the `-lts` images block the UI and API
until an LTS license is activated (`LTS_REQUIRED_ACTIVATION`), which conflicts with D5
(Community Edition only). Tested 2026-11-15: `7.261109.0` runs fully as Community
Edition. **Consequence:** no vendor long-term branch; the compat check (M3) and a
tested backup (M1) are what make upgrades safe.

## D13 — LeakRadar points: free by default, spending only on approval (2026-11-16)
**Decision:** the LeakRadar connector reads only free data unless spending is switched on
(`LEAKRADAR_SPEND_ENABLED`, off by default). With it on, a record is unlocked only when an
analyst approved that record in OpenCTI, the daily points cap is not reached, and the
spend ledger shows it was not bought before. The free client stays read-only; spending
lives in its own code path. **Why:** the owner wants the full record for findings worth
paying for; points are money, so no loop, retry or score may spend them on its own.
**Consequence:** spending ships with tests for each refusal (switch off, no approval,
over the cap, bought before), and is tested live only once the paid plan is active.
Dev keeps the switch off (docs/ARCHITECTURE.md, Environments).
**Amended 2026-11-30 (#178):** the owner chose where approval happens: an admin's confirm click on
the settings page's **Leaked logins** tab, after the page shows the cost of what is selected. The
label in OpenCTI is no longer used. What stays the same:
- free by default: the daily points cap is set on that page, starts at 0, and 0 means off;
- the cap is checked before every unlock;
- a ledger records each unlock with the real points (points before minus after);
- LeakRadar charges only newly unlocked logins;
- no loop, retry or score spends.

The spending code is `services/settings/src/service_settings/unlock.py`, and it is the only code that
spends.

**Amended 2026-11-30 (#203), replacing "passwords never go into OpenCTI":** what is saved to
OpenCTI is stored as found. Dark web posts keep their full text, and saving Leaked logins stores the
password of each unlocked login in its Report. **Why:** analysts need the exact leaked value to
confirm and act on an exposure. **Consequence:** anyone whose OpenCTI rights include TLP:AMBER can
read these passwords, every backup holds them, and PDFs or exports of these Reports carry them.
Still true: these objects are TLP:AMBER; stored URLs keep only scheme, host and path; forum text is
escaped or in a plain-text block; locked logins have no password. HEX703 alerts (services/alerting) and
logs never get the text; they show a Report's name, so a post's title is masked there (best effort, `redact.py`).
Reports saved before this change stay redacted until the same post is saved again.

## D14 — The one-click update installs only releases signed with an SSH key (2026-12-01, #228) — superseded by D16
**Decision:** the update takes the newest git tag `release/<date>` that is signed with an SSH key listed
in `/etc/hex703/release_signers` on the server, never `main`. The repo owner holds the private key, off
the server, and makes releases with `deploy/release.sh` from a commit whose CI passed. A release with
the same OpenCTI runs the same steps as one with a newer OpenCTI (inventory, backup, build, up,
compare). **Why:** the job runs as root, and GitHub's free plan cannot protect `main` of a private
repository (#22), so a push to `main` must not be enough to run code on the server. SSH needs no new
tool: git and ssh-keygen are there already. **Consequence:** without the key nothing can be installed
by one click; a lost key is replaced by a new one on the server (docs/runbook.md, Signed releases).
Deploying by hand over SSH (docs/START-HERE.md) is not changed by this and stays under its own rules.

## D15 — HTTPS by a proxy with a private certificate, prepared and off by default (2026-12-01, #20)
**Decision:** HTTPS is a Caddy proxy in its own compose profile (`tls`), off by default. Its certificate comes from
the company's authority, or from a private one made by `deploy/make-certs.sh` on the owner's PC, whose key never
reaches the server and which may sign only for the server's name. **Why:** today both pages listen on localhost and
are reached through encrypted tunnels, so nothing is open without TLS; a public authority would need the
name in public DNS. Caddy reads two files and has nothing to keep. **Consequence:** turning it on is five steps
(docs/setup.md, HTTPS). The settings page behind it waits for #253.

## D16 — The one-click update installs the newest commit on main; no signed releases (2026-12-02, #294)
**Decision:** replaces D14. The update offers and installs the newest commit of `main` on GitHub, by its
full commit id, when it is newer than the installed code and its OpenCTI is not older than the running one.
There are no release tags, no release key, no `deploy/release.sh` and no `/etc/hex703/release_signers`.
Everything else D14's update did stays: backups on, every `.env` key the new compose file needs, inventory
save and compare, the stack lock, the request checks. **Why:** making and guarding a signing key for every
update costs more than it protects at this stage; `main` is merged only with green CI and the server
already tracks it. **Consequence (accepted):** anyone who can push to `main` can get code run as root on
the server by an admin's click on **Update now**; who may push to the repository is the guard.
