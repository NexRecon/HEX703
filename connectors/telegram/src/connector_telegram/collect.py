"""Read new messages from the listed chats, keep those that name a watchlist term.

Text only (D10): the Telegram client is wrapped in TextOnly, which refuses every download
call, and each message is reduced to its id, date and text at once, so no media object
reaches the rest of the code. Nothing is written to disk except the state file.

Dedup: the state file keeps the newest message id read per chat; the next poll asks
Telegram only for newer ones. State moves on only after the hits were sent, so a crash
re-reads, and the Report ids (stix.py) make a re-import update instead of duplicate.
"""

import json
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from connector_telegram import stix
from connector_telegram.chats import Chat
from hex_common import countries
from hex_common import textmatch as match

log = logging.getLogger(__name__)


class TextOnly:
    """Wraps the Telethon client; any attribute with "download" in its name raises."""

    def __init__(self, client):
        self._client = client

    def __getattr__(self, name: str):
        if "download" in name.lower():
            raise PermissionError(f"{name}: the Telegram collector never downloads (D10)")
        return getattr(self._client, name)


@dataclass(frozen=True)
class Message:
    id: int
    date: datetime
    text: str


async def new_messages(client, chat: Chat, last_id: int, first_run: int) -> tuple[list, int]:
    """Messages newer than last_id (on the first run: the newest `first_run`), with text,
    and the newest id seen, text or not."""
    kwargs = {"min_id": last_id} if last_id else {"limit": first_run}
    found, newest = [], last_id
    async for m in client.iter_messages(chat.ref, **kwargs):
        newest = max(newest, m.id)
        if m.message:  # text or caption; m.media is never touched
            found.append(Message(m.id, m.date, m.message))
    return found, newest


async def poll(client, chats, terms, state: dict, send, first_run: int, known=()) -> int:
    """One pass over every chat; updates `state` in place. Returns the number of hits.
    `known`: the countries to look for in hits (countries.read).
    A chat that fails is logged and keeps its state; the others go on."""
    total = 0
    for chat in chats:
        key = str(chat.ref)
        try:
            messages, newest = await new_messages(client, chat, state.get(key, 0), first_run)
        except Exception as e:  # not a member, renamed, banned: tell, keep going
            log.error("chat %s (%s): %s: %s", chat.name, key, type(e).__name__, e)
            continue
        objects, hits = [], 0
        for m in messages:
            if not (found := match.hits(m.text, terms)):
                continue
            published = m.date.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            named = countries.mentioned(m.text, known)
            objects += [
                *stix.vulnerabilities(m.text),
                stix.report(chat, m.id, published, m.text, found, named),
            ]
            hits += 1
        if objects:
            send(stix.bundle(objects))
        state[key] = newest
        total += hits
        log.info("chat %s: %d new messages, %d hits", chat.name, len(messages), hits)
    return total


def load_state(path: Path) -> dict:
    return json.loads(path.read_text()) if path.is_file() else {}


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, path)  # a crash mid-write never leaves half a file
