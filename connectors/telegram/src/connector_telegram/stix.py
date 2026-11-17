"""A watchlist hit -> STIX 2.1: one Report per message, linked to the chat's Channel.

The Report is named after the message's t.me link (stable even if the Channel is renamed),
and its id comes from that name, so importing the same message again
updates the same Report instead of adding one. The description is the message text;
the external reference links back to the message on t.me.
"""

import pycti
import stix2

from connector_telegram.chats import Chat

AUTHOR = stix2.Identity(
    id=pycti.Identity.generate_id("HEX703 Telegram collector", "system"),
    name="HEX703 Telegram collector",
    identity_class="system",
)


def report(chat: Chat, message_id: int, published: str, text: str, terms) -> stix2.Report:
    name = f"Telegram {chat.link(message_id)}"
    matched = ", ".join(f"{t.kind} '{t.value}'" for t in terms)
    return stix2.Report(
        id=pycti.Report.generate_id(name, published),
        name=name,
        published=published,
        description=f"{text}\n\nWatchlist match: {matched}.",
        report_types=["threat-report"],
        labels=["telegram", "asset-match"],
        created_by_ref=AUTHOR.id,
        object_refs=[chat.channel_id],
        external_references=[{"source_name": "Telegram", "url": chat.link(message_id)}],
    )


def bundle(reports: list) -> str:
    return stix2.Bundle(objects=[AUTHOR, *reports]).serialize()
