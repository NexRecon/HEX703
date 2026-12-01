# connector-telegram

Reads the Telegram groups and channels listed in OpenCTI with a dedicated company
account, and sends every message that names a watchlist term (D9) to OpenCTI: one Report
per message, with the message text, a link back to it on t.me, and a link to the chat's
Channel object. Messages that match nothing are not stored anywhere.

**Text only (D10).** It never downloads a file, photo or any media. The Telegram client is
wrapped so that every download call raises, and each message is reduced to id, date and
text before anything else sees it (`tests/test_collect.py` proves both).

## What a hit links to

Each hit Report contains the chat's Channel and what the message is about. A mention is not
a claim that anyone targets these, so no relationship is created:

- **CVEs** named in the text (`CVE-2026-41940`, any case): the CVE's Vulnerability in OpenCTI.
- **The chat's country:** in OpenCTI, give the chat's Channel a relationship *targets* a
  Country (Channel > Knowledge). Every hit from that chat then contains the Country.
- **Countries named in the text**, matched like an Arabic watchlist keyword against each
  Country's name and aliases in OpenCTI. Its names there are official ("Syrian Arab
  Republic"), so add the names people write as aliases of the countries that matter, in
  English and Arabic (Locations > Countries > the country > Update > Aliases). Latin aliases of
  3 characters or fewer (the ISO codes) are ignored; short Arabic names are kept. Changes apply on the next pass.

These links let the CVE view (`docs/runbooks/cve-view.md`, #29) count Telegram mentions per
country.

## What counts as a match

- Whole words, any case: `Acme` matches "acme leaked" but not "acmesoft". Spaces inside a
  term match any spacing.
- Domains also match their subdomains (`mail.example.com`), never a longer domain
  (`example.com.evil.net`); emails match exactly.
- Hidden characters cannot break a word: diacritics, tatweel and zero-width characters are
  ignored on both sides.
- Arabic spelling variants count as the same letter: the hamza forms of alef and alef wasla
  are plain alef, alef maqsura is ya, taa marbuta is haa (so Hama written either way matches).
- Arabic terms also match with the particles written joined to a word: and (wa, fa),
  in / like / for (bi, ka, li), the article (al; li + al = lil), and common endings
  (pronouns, dual, plurals). A term ending in alef, like a country, also matches its
  adjective forms: the term for Syria matches "and Syria", "in Syria", "the Syrian", "Syrians".
- A term that starts with the article needs it in the message: the term for "the Assad"
  matches "and the Assad" or "for the Assad" but not the bare word "lion".
- No stemming beyond that: add other word forms you care about as their own watchlist
  terms. `tests/test_match.py` lists what matches and what must not.

## When something fails

- **Chats are independent:** one that cannot be read, or whose messages cannot be imported,
  never stops the others.
- **A message OpenCTI does not take** is kept in the state file and tried again on later passes
  until it is taken (or deleted in Telegram, which is logged); newer messages go on meanwhile.
  After 3 failed imports in one pass, a chat's other matches wait in the same list, so the other
  chats are not held up. The ones that failed go to its end, so each gets its turn; none is
  dropped. While any wait, every pass logs an error with their number.
- **A lost chat** (gone, banned, no longer a member, name not found) is logged as an error on
  every pass. After 3 such passes its Channel gets one Note, labelled `hex-alert` and
  `sev:medium`, so the analysts' alert trigger shows it (`services/alerting/README.md`). Messages
  OpenCTI does not take get a Note of their own the same way. A good pass starts the count
  again and is only logged.
- **Telegram down, limiting the account, or refusing its session** (revoked, account banned) is
  not about one chat: an error in the log on every pass and no Note. Such a pass neither adds to
  a chat's count nor resets it. A refused session needs a new login (Setup, step 2).
- **Renames:** from its first pass on, a chat is known by its Telegram id: it is still read
  under its old listed name, and listing the new name goes on where the old one stopped. When
  a message arrives under a new name, a warning is logged; the Report's link uses the new
  name, its own name the listed one.
- **The listed name now belongs to another chat:** that one is not read. If it is the one you
  want, take the `hex-telegram` label off the Channel, wait for one pass (the log's number of
  chats goes down), then set it again: the name is then looked up at Telegram afresh, no restart
  needed. The new chat starts as one seen for the first time.

Known limits: edits and deletions of messages already read are not seen (a Report keeps the
text as first read; seeing them needs a re-read of old messages or Telegram's update stream).
A Report's name is the message's link, because its id comes from that name. List a chat in one
Channel only: two Channels of one chat share one position.

## Security notes

- **Account:** use a dedicated company Telegram account on a company phone number, never a
  person's own. It must already be a member of private groups: the collector never joins,
  leaves or posts; it only reads.
- **The session file is the account.** Anyone holding `deploy/secrets/telegram_session`
  can read and write as that account. It stays `600` under `deploy/secrets/`, is never
  printed, pasted or committed. To revoke it: Telegram > Settings > Devices > end the
  session, then delete the file and log in again.
- **Rate limits:** one pass every `TELEGRAM_POLL_SECONDS` (5 minutes by default), only
  messages newer than the last one read. Telethon waits out Telegram's flood limits by
  itself; keep the list of chats and the poll rate modest, or Telegram may limit the account.
- **What is stored:** in OpenCTI, the full, unredacted text of matching messages (it can hold
  personal data and leaked details; OpenCTI's access rules and retention apply). Reports and
  problem Notes are **TLP:AMBER**, like LeakRadar's findings: even when the chat is public, they
  say what is on our watchlist. Reports imported before this marking keep having none. CVEs
  are public and stay unmarked. On disk, only the state file, no text: per chat the newest
  message id, its Telegram id and access hash (useless without the session), the ids of
  messages to retry and since when it fails.

## Setup

1. API id and hash for the account: log in at https://my.telegram.org > API development
   tools. The hash is a secret, the id is not:

   ```bash
   printf 'CHANGE_ME' > deploy/secrets/telegram_api_hash && chmod 600 deploy/secrets/telegram_api_hash
   # replace CHANGE_ME with the hash in an editor; never paste it into chat or a command line
   ```

2. Log in once (asks for the phone number, the code Telegram sends, the 2FA password):

   ```bash
   TELEGRAM_API_ID=<id> TELEGRAM_API_HASH_FILE=deploy/secrets/telegram_api_hash \
   TELEGRAM_SESSION_FILE=deploy/secrets/telegram_session \
   uv run python -m connector_telegram.login
   ```

3. List the chats in OpenCTI: Arsenal > Channels > create one per chat, label it
   `hex-telegram`, and put the chat in the name or an alias: `@username`,
   `t.me/username`, or `-100...` (a private group's id). Invite links do not work: join
   with the account first.

## Run

As a service: create its own OpenCTI user and token once (read and create/update knowledge;
no delete, merge or admin rights), with the labels it puts on reports:

```bash
deploy/connector-user.sh telegram telegram asset-match hex-alert sev:medium   # writes deploy/secrets/connector_telegram_token
```

Then put the API id in `TELEGRAM_API_ID` in `deploy/.env`, add `telegram` to
`COMPOSE_PROFILES`, then `sudo docker compose -f deploy/docker-compose.yml up -d`
(`docs/connectors.md`). The state file lives in the `telegramstate` volume, so a restart reads
no old messages. By hand, for a test:

`OPENCTI_TOKEN_FILE` is a file holding an OpenCTI API token, the raw value only (use
`deploy/secrets/connector_telegram_token`).

```bash
OPENCTI_TOKEN_FILE=<token file> TELEGRAM_API_ID=<id> \
TELEGRAM_API_HASH_FILE=deploy/secrets/telegram_api_hash \
TELEGRAM_SESSION_FILE=deploy/secrets/telegram_session \
uv run python -m connector_telegram
```

| Setting | Default | Meaning |
|---|---|---|
| `OPENCTI_URL` | `http://127.0.0.1:8080` | OpenCTI API |
| `OPENCTI_TOKEN_FILE` | — | file with an OpenCTI API token |
| `TELEGRAM_API_ID` | — | the account's API id |
| `TELEGRAM_API_HASH_FILE` | — | file with the API hash; `CHANGE_ME` is refused |
| `TELEGRAM_SESSION_FILE` | — | file with the session written by the login step |
| `TELEGRAM_POLL_SECONDS` | `300` | pause between passes |
| `TELEGRAM_FIRST_RUN_MESSAGES` | `200` | newest messages read from a chat seen for the first time |
| `TELEGRAM_STATE_FILE` | `telegram-state.json` | newest message id read per chat, what to retry |

The watchlist and the chat list are read again on every pass, so changes in OpenCTI apply
without a restart.

A Telegram request with no answer after 2 minutes ends with an ERROR in the log, and the next pass
connects again with a new client (#237). Positions do not move, so what was posted meanwhile is
read then.
