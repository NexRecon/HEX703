"""A watchlist hit -> STIX 2.1: one Report per message, linked to the chat's Channel.

The Report is named after the message's t.me link (stable even if the Channel is renamed),
and its id comes from that name, so importing the same message again
updates the same Report instead of adding one. The description is the message text;
the external reference links back to the message on t.me.

The Report also contains what the message is about (#88): the CVEs it names and the
countries (the chat's own, and those it names). A mention is not a claim that anyone
targets them, so no relationship is created.
"""

import re

import pycti
import stix2

from connector_telegram import match
from connector_telegram.chats import Chat

_CVE = re.compile(r"(?<![\w-])CVE-([0-9]{4})-([0-9]{4,7})(?!\w)", re.IGNORECASE)

AUTHOR = stix2.Identity(
    id=pycti.Identity.generate_id("HEX703 Telegram collector", "system"),
    name="HEX703 Telegram collector",
    identity_class="system",
)


def vulnerabilities(text: str) -> list[stix2.Vulnerability]:
    """One Vulnerability per CVE id the text names; the same id OpenCTI gives that CVE."""
    names = dict.fromkeys(f"CVE-{y}-{n}" for y, n in _CVE.findall(match.normalize(text)))
    return [stix2.Vulnerability(id=pycti.Vulnerability.generate_id(n), name=n) for n in names]


def report(
    chat: Chat, message_id: int, published: str, text: str, terms, countries=()
) -> stix2.Report:
    """`countries`: standard_ids of the countries the text names (countries.mentioned)."""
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
        object_refs=list(
            dict.fromkeys(
                [chat.channel_id, *chat.countries, *countries]
                + [v.id for v in vulnerabilities(text)]
            )
        ),
        external_references=[{"source_name": "Telegram", "url": chat.link(message_id)}],
    )


def bundle(objects: list) -> str:
    """Deduplicated by id: a CVE named in several messages appears once."""
    return stix2.Bundle(objects=list({o.id: o for o in [AUTHOR, *objects]}.values())).serialize()
