"""A watchlist hit -> STIX 2.1: one Report per message, linked to the chat's Channel.

The Report is named after the message's t.me link, as the Channel lists the chat (stable even
if the Channel or the chat is renamed), and its id comes from that name, so importing the same
message again updates the same Report instead of adding one. The description is the message
text; the external reference links back to the message on t.me, under the chat's current name.
Every Report is TLP:AMBER, like LeakRadar's: its text is unredacted and names our watchlist.

The Report also contains what the message is about (#88): the CVEs it names and the
countries (the chat's own, and those it names). A mention is not a claim that anyone
targets them, so no relationship is created.
"""

import pycti
import stix2

from connector_telegram.chats import Chat
from hex_common.i18n import t
from hex_common.textmatch import cve_ids

AUTHOR = stix2.Identity(
    id=pycti.Identity.generate_id("HEX703 Telegram collector", "system"),
    name="HEX703 Telegram collector",
    identity_class="system",
)
AMBER = [stix2.TLP_AMBER.id]


def vulnerabilities(text: str) -> list[stix2.Vulnerability]:
    """One Vulnerability per CVE id the text names; the same id OpenCTI gives that CVE."""
    return [
        stix2.Vulnerability(id=pycti.Vulnerability.generate_id(n), name=n) for n in cve_ids(text)
    ]


def report(
    chat: Chat, message_id: int, published: str, text: str, terms, countries=(), now=None
) -> stix2.Report:
    """`countries`: standard_ids of the countries the text names (countries.mentioned).
    `now`: the chat's current name if it was renamed, for the link only (Chat.link)."""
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
        object_marking_refs=AMBER,
        object_refs=list(
            dict.fromkeys(
                [chat.channel_id, *chat.countries, *countries]
                + [v.id for v in vulnerabilities(text)]
            )
        ),
        external_references=[{"source_name": "Telegram", "url": chat.link(message_id, now)}],
    )


def problem(chat: Chat, kind: str, since: str, why: str) -> stix2.Note:
    """A Note on the chat's Channel: it cannot be read, or its messages cannot be stored (`kind`:
    read or store). The labels are those of our alert notes, so the analysts' hex-alert trigger
    shows it."""
    content = t(f"telegram.problem.{kind}", chat=chat.name, ref=chat.ref, since=since, why=why)
    return stix2.Note(
        id=pycti.Note.generate_id(since, content),
        created=since,
        abstract=t("telegram.problem.abstract", chat=chat.name)[:250],
        content=content,
        created_by_ref=AUTHOR.id,
        object_refs=[chat.channel_id],
        labels=["hex-alert", "sev:medium"],
        object_marking_refs=AMBER,
    )


def bundle(objects: list) -> str:
    """Deduplicated by id: a CVE named in several messages appears once."""
    return stix2.Bundle(objects=list({o.id: o for o in [AUTHOR, *objects]}.values())).serialize()
