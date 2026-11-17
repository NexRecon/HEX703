"""One-time login of the company Telegram account; writes the session to its secret file.

    TELEGRAM_API_ID=... TELEGRAM_API_HASH_FILE=deploy/secrets/telegram_api_hash \
    TELEGRAM_SESSION_FILE=deploy/secrets/telegram_session \
    uv run python -m connector_telegram.login

Telethon asks for the phone number, the login code and the 2FA password on the terminal.
The session is never printed; it gives full access to the account, so treat it like a
password. Refuses to overwrite a session file that is not a placeholder.
"""

import asyncio
import os
from pathlib import Path

from telethon import TelegramClient
from telethon.sessions import StringSession

from hex_common import settings


async def _login(api_id: int, api_hash: str):
    async with TelegramClient(StringSession(), api_id, api_hash) as tg:  # prompts on the terminal
        return tg.session.save(), await tg.get_me()


def main() -> None:
    path = Path(settings.get("TELEGRAM_SESSION_FILE"))
    if path.is_file() and not path.read_text().strip().startswith(settings.PLACEHOLDER_PREFIX):
        raise SystemExit(f"{path} already holds a session; delete it first to log in again")
    api_id, api_hash = settings.get_int("TELEGRAM_API_ID"), settings.secret("TELEGRAM_API_HASH")
    session, me = asyncio.run(_login(api_id, api_hash))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(session)
    print(f"Logged in as user id {me.id}; session written to {path}")


if __name__ == "__main__":
    main()
