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
