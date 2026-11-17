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
- **What is stored:** in OpenCTI, the full text of matching messages (it can hold personal
  data and leaked details; OpenCTI's access rules and retention apply). On disk, only the
  state file: the newest message id per chat, no text.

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
deploy/connector-user.sh telegram telegram asset-match   # writes deploy/secrets/connector_telegram_token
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
| `TELEGRAM_STATE_FILE` | `telegram-state.json` | newest message id read per chat |

The watchlist and the chat list are read again on every pass, so changes in OpenCTI apply
without a restart.
