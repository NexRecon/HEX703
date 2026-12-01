"""Poll the listed Telegram chats and send watchlist hits to OpenCTI. Setup: README.md.

uv run python -m connector_telegram
"""

import asyncio
import logging
from pathlib import Path

import pycti
from telethon import TelegramClient
from telethon.sessions import StringSession

from connector_telegram import chats, collect
from hex_common import countries, settings, stix_import, watchlist

log = logging.getLogger("connector_telegram")


def telegram() -> TelegramClient:
    return TelegramClient(
        StringSession(settings.secret("TELEGRAM_SESSION")),
        settings.get_int("TELEGRAM_API_ID"),
        settings.secret("TELEGRAM_API_HASH"),
        raise_last_call_error=True,  # else an outage is a ValueError, like a name nobody has
    )


async def run() -> None:
    api = pycti.OpenCTIApiClient(
        settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
        settings.secret("OPENCTI_TOKEN"),
        log_level="error",
    )
    tg = telegram()
    state_path = Path(settings.get("TELEGRAM_STATE_FILE", "telegram-state.json"))
    every = settings.get_int("TELEGRAM_POLL_SECONDS", 300)
    first_run = settings.get_int("TELEGRAM_FIRST_RUN_MESSAGES", 200)

    await tg.connect()  # never tg.start(): that would prompt for a phone number
    if not await tg.is_user_authorized():
        raise settings.SettingsError(
            "TELEGRAM_SESSION is not logged in, or Telegram has an outage; if this stays, run the"
            " login step"
        )
    client = collect.TextOnly(tg)

    def send(bundle_json: str) -> list[str]:
        return stix_import.import_bundle(api, bundle_json)  # -> what OpenCTI did not take (#189)

    while True:
        state = collect.load_state(state_path)
        try:
            terms, listed, known = watchlist.read(api), chats.read(api), countries.read(api)
            hits = await collect.poll(client, listed, terms, state, send, first_run, known)
        except Exception as e:  # OpenCTI down for a moment: state is not saved, retry next pass
            log.error("pass skipped: %s: %s", type(e).__name__, e)
        else:
            collect.save_state(state_path, state)
            log.info("%d chats, %d watchlist terms, %d hits sent", len(listed), len(terms), hits)
        await asyncio.sleep(every)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    asyncio.run(run())


if __name__ == "__main__":
    main()
