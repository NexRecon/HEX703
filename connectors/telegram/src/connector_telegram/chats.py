"""The chats to read: OpenCTI Channel objects labelled hex-telegram (like the watchlist, D9).

The Channel's name or one of its aliases names the chat: `@username`, `t.me/username`
(`https://` optional) or a numeric id `-100...` for a private group the account has joined.
The collector never joins a chat itself; joining is a human decision.
A Channel that `targets` a Country (set by an analyst) ties the chat to that country: every
hit from it contains the Country (#88).
"""

import logging
import re
from dataclasses import dataclass

CHAT_LABEL = "hex-telegram"

_QUERY = """query TelegramChats($filters: FilterGroup, $after: ID) {
  channels(first: 500, after: $after, filters: $filters) {
    edges {
      node {
        standard_id name aliases
        stixCoreRelationships(relationship_type: "targets", toTypes: ["Country"], first: 50) {
          edges { node { to { ... on Country { standard_id } } } }
        }
      }
    }
    pageInfo { endCursor hasNextPage }
  }
}"""

_FILTERS = {
    "mode": "and",
    "filterGroups": [],
    "filters": [{"key": ["objectLabel"], "values": [CHAT_LABEL]}],
}

_USERNAME = re.compile(r"^(?:@|(?:https?://)?t\.me/)([A-Za-z][A-Za-z0-9_]{3,31})/?$")
_PRIVATE_ID = re.compile(r"^-100\d{5,}$")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Chat:
    channel_id: str  # standard_id of the OpenCTI Channel, linked from every hit
    name: str
    ref: str | int  # what Telethon resolves: a username or a private group's id
    countries: tuple[str, ...] = ()  # standard_ids of the Countries the Channel targets

    def link(self, message_id: int, ref: str | int | None = None) -> str:
        """`ref`: what the chat is called now, when that is not what the Channel lists."""
        ref = ref or self.ref
        if isinstance(ref, str):
            return f"https://t.me/{ref}/{message_id}"
        return f"https://t.me/c/{str(ref)[4:]}/{message_id}"  # drop the -100 prefix


def ref(names: list[str]) -> str | int | None:
    for n in names:
        n = (n or "").strip()
        if m := _USERNAME.match(n):
            return m.group(1).lower()
        if _PRIVATE_ID.match(n):
            return int(n)
    return None


def read(client) -> list[Chat]:
    """All listed chats. `client` is a pycti OpenCTIApiClient (anything with .query)."""
    chats, after = [], None
    while True:
        page = client.query(_QUERY, {"filters": _FILTERS, "after": after})["data"]["channels"]
        for e in page["edges"]:
            node = e["node"]
            r = ref([node["name"], *(node.get("aliases") or [])])
            if r is None:
                log.warning("channel %r names no Telegram chat (see README), skipped", node["name"])
            else:
                rels = (node.get("stixCoreRelationships") or {}).get("edges") or []
                places = tuple(e["node"]["to"]["standard_id"] for e in rels if e["node"]["to"])
                chats.append(Chat(node["standard_id"], node["name"], r, places))
        if not page["pageInfo"]["hasNextPage"]:
            return chats
        after = page["pageInfo"]["endCursor"]
