"""Read new messages from the listed chats, keep those that name a watchlist term.

Text only (D10): the Telegram client is wrapped in TextOnly, which refuses every download
call, and each message is reduced to its id, date and text at once, so no media object
reaches the rest of the code. Nothing is written to disk except the state file:
  positions  newest message id read per chat id (per username until the chat is first read)
  peers      listed name -> [chat id, access hash], so a rename changes nothing (#199)
  refused    chat id -> ids of the messages OpenCTI did not take, retried on every pass
  problems   "read" (the chat) and "store" (its messages): Channel -> since when that fails,
             in how many passes, and whether a Note says so

Dedup: the next poll asks Telegram only for messages newer than the position. State moves on
only after the hits were sent, so a crash re-reads, and the Report ids (stix.py) make a
re-import update instead of duplicate.
"""

import json
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from telethon.errors import (
    AuthKeyError,
    ChannelInvalidError,
    FloodError,
    InvalidDCError,
    ServerError,
    TimedOutError,
    UnauthorizedError,
)
from telethon.tl.types import InputPeerChannel
from telethon.utils import get_input_peer, get_peer_id

from connector_telegram import stix
from connector_telegram.chats import Chat
from hex_common import countries
from hex_common import textmatch as match

log = logging.getLogger(__name__)

NOTE_AFTER = 3  # passes a chat fails, with no good one between, before its Channel gets a Note
FAILS_PER_PASS = 3  # imports that may fail per chat and pass: pycti spends seconds on each
RETRY_PER_PASS = 100  # messages Telegram returns by id in one request
# Telegram is down, limits the account or refuses its session: says nothing about one chat
NOT_THE_CHAT = (
    OSError, FloodError, ServerError, TimedOutError, InvalidDCError,
    UnauthorizedError, AuthKeyError,
)  # fmt: skip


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


async def new_messages(client, peer, last_id: int, first_run: int, retry) -> tuple:
    """Messages with text newer than last_id (on the first run: the newest `first_run`), oldest
    first, then those in `retry`, in its order; the newest id seen, text or not; and the chat's
    current usernames (None when no message told them)."""
    kwargs = {"min_id": last_id} if last_id else {"limit": first_run}
    found, newest, names = [], last_id, None
    async for m in client.iter_messages(peer, **kwargs):
        newest = max(newest, m.id)
        if m.chat and names is None:
            names = [m.chat.username, *(u.username for u in m.chat.usernames or () if u.active)]
            names = [n.lower() for n in names if n]
        if m.message:  # text or caption; m.media is never touched
            found.append(Message(m.id, m.date, m.message))
    found.sort(key=lambda m: m.id)
    if retry:
        async for m in client.iter_messages(peer, ids=retry):
            if m and m.message:  # None: deleted since
                found.append(Message(m.id, m.date, m.message))
    return found, newest, names


async def resolve(client, chat: Chat) -> InputPeerChannel:
    """A username is looked up at Telegram (get_input_entity would take the session's memory of
    who had it), so call this only for a name with no known peer."""
    if isinstance(chat.ref, str):
        peer = get_input_peer(await client.get_entity(chat.ref))
    else:
        peer = await client.get_input_entity(chat.ref)
    if not isinstance(peer, InputPeerChannel):
        raise ValueError("not a group or channel")
    return peer


async def read_chat(client, chat: Chat, terms, state: dict, send, first_run, known) -> tuple:
    """-> (hits sent, ids of the messages OpenCTI has not taken). Those are fetched by id on later
    passes, so one bad message neither holds the chat back nor is skipped. After FAILS_PER_PASS
    failures the rest wait in the same list, ahead of those that failed, so all get their turn."""
    ref, positions, peers = str(chat.ref), state["positions"], state["peers"]
    peer = InputPeerChannel(*peers[ref]) if ref in peers else await resolve(client, chat)
    peers[ref] = [peer.channel_id, peer.access_hash]
    key = str(get_peer_id(peer))
    # the second: kept under the username before #199
    last = max(positions.get(key, 0), positions.get(ref, 0))
    waiting = state["refused"].get(key, [])
    retry, later = waiting[:RETRY_PER_PASS], waiting[RETRY_PER_PASS:]
    try:
        read = await new_messages(client, peer, last, first_run, retry)
    except ChannelInvalidError:  # an access hash belongs to the account: a new login needs another
        fresh = await resolve(client, chat)
        if fresh.channel_id != peer.channel_id:
            raise LookupError("this name belongs to another chat now") from None
        peers[ref] = [fresh.channel_id, fresh.access_hash]
        read = await new_messages(client, fresh, last, first_run, retry)
    messages, newest, names = read
    now = None
    if isinstance(chat.ref, str) and names is not None and chat.ref not in names:
        now = names[0] if names else int(key)
        log.warning("chat %s: @%s is now %s; update the Channel", chat.name, ref, now)
    if gone := set(retry) - {m.id for m in messages}:
        log.warning("chat %s: deleted before OpenCTI took them: %s", chat.name, sorted(gone))
    hits, untried, failed = 0, [], []
    for m in messages:
        try:
            if not (found := match.hits(m.text, terms)):
                continue
            if len(failed) >= FAILS_PER_PASS:
                untried.append(m.id)
                continue
            published = m.date.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            named = countries.mentioned(m.text, known)
            report = stix.report(chat, m.id, published, m.text, found, named, now)
            lost = send(stix.bundle([*stix.vulnerabilities(m.text), report]))
            # the Report alone decides: OpenCTI refuses it when an object it needs is missing
            taken = report.id not in (lost or ())
        except Exception as e:  # its text could quote the message: type only
            log.error("chat %s: message %d: %s", chat.name, m.id, type(e).__name__)
            taken = False
        if taken:
            hits += 1
        else:
            failed.append(m.id)
    positions[key] = newest
    if ref != key:
        positions.pop(ref, None)  # moved to the chat's id
    state["refused"].pop(key, None)
    if refused := untried + later + failed:
        state["refused"][key] = refused
    log.info("chat %s: %d new messages, %d hits", chat.name, len(messages), hits)
    return hits, refused


def track(chat: Chat, kind: str, why: str, state: dict, send) -> None:
    """Logs a chat's problem on every pass and, after NOTE_AFTER of them, writes it once as a Note
    on its Channel. No `why`: that is fine again. `kind`: "read" (the chat) or "store" (its
    messages); each is counted and noted apart."""
    problems = state["problems"][kind]
    if not why:
        if problems.pop(chat.channel_id, None):
            log.info("chat %s: %s works again", chat.name, kind)
        return
    log.error("chat %s (%s): %s", chat.name, chat.ref, why)
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    p = problems.setdefault(chat.channel_id, {"since": since, "passes": 0, "noted": False})
    p["passes"] += 1
    if p["passes"] >= NOTE_AFTER and not p["noted"]:
        try:
            note = stix.problem(chat, kind, p["since"], why)
            p["noted"] = note.id not in (send(stix.bundle([note])) or ())
        except Exception as e:  # tried again next pass
            log.error("chat %s: note not stored: %s: %s", chat.name, type(e).__name__, e)


async def poll(client, chats, terms, state: dict, send, first_run: int, known=(),
               unreached: list | None = None) -> int:  # fmt: skip
    """One pass over every chat; updates `state` in place. Returns the number of hits.
    `send(bundle)` -> the ids OpenCTI did not take. `known`: the countries to look for in hits
    (countries.read). A chat that fails keeps its state; the others go on. `unreached` gets each
    chat that Telegram itself kept from being read (NOT_THE_CHAT)."""
    total = 0
    # A Channel no longer listed forgets its chat: listing it again looks its name up afresh.
    refs, ids = {str(c.ref) for c in chats}, {c.channel_id for c in chats}
    state["peers"] = {k: v for k, v in state["peers"].items() if k in refs}
    for kind, problems in state["problems"].items():
        state["problems"][kind] = {k: v for k, v in problems.items() if k in ids}
    for chat in chats:
        try:
            hits, refused = await read_chat(client, chat, terms, state, send, first_run, known)
        except NOT_THE_CHAT as e:
            log.error("chat %s (%s): %s: %s", chat.name, chat.ref, type(e).__name__, e)
            if unreached is not None:
                unreached.append(chat)
        except Exception as e:  # not a member, gone, banned: tell, keep going
            track(chat, "read", f"{type(e).__name__}: {e}"[:300], state, send)
        else:
            total += hits
            track(chat, "read", "", state, send)
            some = ", ".join(map(str, refused[-5:]))  # the end of the list failed last
            why = f"{len(refused)} messages not taken by OpenCTI, e.g. {some}" if refused else ""
            track(chat, "store", why, state, send)
    return total


def load_state(path: Path) -> dict:
    problems = {"read": {}, "store": {}}
    state = {"positions": {}, "peers": {}, "refused": {}, "problems": problems}
    saved = json.loads(path.read_text()) if path.is_file() else {}
    if isinstance(saved.get("positions"), dict):
        return state | saved
    return state | {"positions": saved}  # before #199: newest id per username or chat id


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, path)  # a crash mid-write never leaves half a file
