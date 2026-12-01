"""Read an OpenCTI live stream (server-sent events) from a given event id.

The raw stream (`/stream`) is for admin ("bypass") users only, so the service reads a live
stream collection (`/stream/<id>`) that names its user as a member (README.md, Setup).
"""

import json
import logging

log = logging.getLogger(__name__)

STREAM_NAME = "hex703 alerting"

_FIND = """query AlertStream($search: String) {
  streamCollections(first: 50, search: $search) { edges { node { id name stream_live } } }
}"""


def find(client, name: str = STREAM_NAME) -> str | None:
    """Id of the live stream collection with this exact name the user may read."""
    edges = client.query(_FIND, {"search": name})["data"]["streamCollections"]["edges"]
    return next((e["node"]["id"] for e in edges if e["node"]["name"] == name), None)


def events(lines):
    """Server-sent event lines -> (event id, event type, data dict), one per event."""
    event_id, kind, data = None, None, []
    for line in lines:
        if line == "":
            if data:
                try:
                    yield event_id, kind, json.loads("\n".join(data))
                except json.JSONDecodeError:  # one bad event must not stall the stream on it
                    log.warning("skipped unreadable stream event %s", event_id)
                    yield event_id, None, {}
            event_id, kind, data = None, None, []
        elif line.startswith("id:"):
            event_id = line[3:].strip()
        elif line.startswith("event:"):
            kind = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())


def connect(session, base_url: str, stream_id: str, token: str, start: str | None):
    """Open the stream; start after event `start`, or at now when None. Returns its lines."""
    params = {"from": start} if start else {}
    r = session.get(
        f"{base_url}/stream/{stream_id}",
        params=params,
        headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
        stream=True,
        timeout=(10, 120),  # read timeout: OpenCTI sends a heartbeat well within this
    )
    r.raise_for_status()
    r.encoding = "utf-8"  # without a charset, requests would read text/* as Latin-1 (Arabic lost)
    return r.iter_lines(decode_unicode=True)


def order(event_id: str) -> tuple[int, int]:
    """A stream event id ("<ms>-<seq>") as Redis orders them: by number, not as text."""
    ms, _, seq = event_id.partition("-")
    return int(ms), int(seq or 0)


def gap(last: str | None, info) -> str | None:
    """From the `connected` event: the stream's first kept event when it is newer than `last`,
    so the events after `last` may be gone. OpenCTI trims its stream (about 2,000,000 events
    by default) and resumes from the oldest event it still holds, without an error (#223).
    None: nothing lost, or nothing to compare."""
    first = info.get("firstEventId") if isinstance(info, dict) else None
    if not last or not isinstance(first, str):
        return None
    try:
        return first if order(first) > order(last) else None
    except ValueError:
        return None


def days_since(event_id: str, now: float) -> int:
    """Whole days from an event id's time to `now` (seconds), rounded up."""
    return int((now * 1000 - order(event_id)[0]) // 86_400_000) + 1
