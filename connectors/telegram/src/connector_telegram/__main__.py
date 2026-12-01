"""Poll the listed Telegram chats and send watchlist hits to OpenCTI. Setup: README.md.

uv run python -m connector_telegram
"""

import asyncio
import contextlib
import logging
from pathlib import Path

import pycti
from telethon import TelegramClient
from telethon.sessions import StringSession

from connector_telegram import chats, collect
from hex_common import countries, heartbeat, settings, stix_import, watchlist

log = logging.getLogger("connector_telegram")

REQUEST_SECONDS = 120  # no answer by then: the connection is taken as lost (#237)


class Client(TelegramClient):
    """Telethon with a time limit on every request: after a lost connection one may never be
    answered, and Telethon waits for it for ever."""

    lost = False

    async def _call(self, *args, **kwargs):
        try:
            async with asyncio.timeout(REQUEST_SECONDS):
                return await super()._call(*args, **kwargs)
        except OSError:  # TimeoutError and ConnectionError too
            self.lost = True
            raise


def telegram() -> Client:
    return Client(
        StringSession(settings.secret("TELEGRAM_SESSION")),
        settings.get_int("TELEGRAM_API_ID"),
        settings.secret("TELEGRAM_API_HASH"),
        raise_last_call_error=True,  # else an outage is a ValueError, like a name nobody has
    )


async def connected(tg: Client | None) -> Client:
    """The client, or a new one when there is none or its connection was lost."""
    if tg and tg.is_connected() and not tg.lost:
        return tg
    if tg:
        log.warning("connection to Telegram lost: connecting again")
        with contextlib.suppress(Exception):
            async with asyncio.timeout(REQUEST_SECONDS):
                await tg.disconnect()
    tg = telegram()
    try:
        async with asyncio.timeout(REQUEST_SECONDS):
            await tg.connect()  # never tg.start(): that would prompt for a phone number
        if not await tg.is_user_authorized():
            raise settings.SettingsError(
                "TELEGRAM_SESSION is not logged in, or Telegram has an outage; if this stays, run"
                " the login step"
            )
    except BaseException:  # not used: leave no half-open connection behind
        with contextlib.suppress(Exception):
            async with asyncio.timeout(REQUEST_SECONDS):
                await tg.disconnect()
        raise
    return tg


async def run() -> None:
    api = pycti.OpenCTIApiClient(
        settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
        settings.secret("OPENCTI_TOKEN"),
        log_level="error",
    )
    state_path = Path(settings.get("TELEGRAM_STATE_FILE", "telegram-state.json"))
    every = settings.get_int("TELEGRAM_POLL_SECONDS", 300)
    first_run = settings.get_int("TELEGRAM_FIRST_RUN_MESSAGES", 200)

    for name in ("TELEGRAM_API_HASH", "TELEGRAM_SESSION"):
        settings.secret(name)  # missing or a placeholder: refuse to start
    settings.get_int("TELEGRAM_API_ID")

    heartbeat.start(every)
    tg = None  # connected in the loop: an outage at start is a failed pass, not a restart (#242)

    def send(bundle_json: str) -> list[str]:
        return stix_import.import_bundle(api, bundle_json)  # -> what OpenCTI did not take (#189)

    while True:
        state = collect.load_state(state_path)
        try:
            tg = await connected(tg)
            client = collect.TextOnly(tg)
            terms, listed, known = watchlist.read(api), chats.read(api), countries.read(api)
            unreached = []
            hits = await collect.poll(
                client, listed, terms, state, send, first_run, known, unreached
            )
        except (
            Exception
        ) as e:  # OpenCTI or Telegram down for a moment: state is not saved, retry next pass
            log.error("pass skipped: %s: %s", type(e).__name__, e)
        else:
            collect.save_state(state_path, state)
            if not listed or len(unreached) < len(listed):  # else Telegram gave nothing at all
                heartbeat.beat(every)
            log.info("%d chats, %d watchlist terms, %d hits sent", len(listed), len(terms), hits)
        await asyncio.sleep(every)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    asyncio.run(run())


if __name__ == "__main__":
    main()
