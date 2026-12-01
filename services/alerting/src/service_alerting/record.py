"""Each alert in full inside OpenCTI, under a short code (#17).

Telegram leaves the company and keeps bot chats on its servers, so it only gets a code such as
`C-17` (severity letter + running number) and the kind of term. The details (the term, the
object, its score, a link) go into OpenCTI as a Note authored by "HEX703", labelled `hex-alert`
and `sev:<severity>`, carrying the matched object's own markings and attached to it. OpenCTI's
own notifications (a trigger on such Notes, README.md) show it to analysts; searching the code
finds it. The stack monitor numbers its alerts apart (`C-S3`), so the two never share a code.
"""

import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path

import pycti
import stix2

from hex_common import stix_import
from service_alerting.rules import ALERT_LABEL as LABEL  # rules skips these: no alert loop
from service_alerting.rules import AUTHOR_ID

LETTERS = {"critical": "C", "high": "H", "medium": "M"}
AUTHOR = stix2.Identity(
    id=AUTHOR_ID,
    name="HEX703",
    identity_class="organization",
)


class Codes:
    """Running alert numbers, kept in a file so a restart never reuses a code.

    shortcut: one process per file (the count is held in memory); a second process on the same
    volume, e.g. a manual `compose run` of the service, would reuse codes. Lock the file if
    that is ever needed."""

    def __init__(self, path: str, prefix: str = ""):
        self.path, self.prefix, self.lock = Path(path), prefix, threading.Lock()
        self.last = json.loads(self.path.read_text())["last"] if self.path.is_file() else 0

    def next(self, severity: str) -> str:
        with self.lock:
            self.last += 1
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"last": self.last}))
            os.replace(tmp, self.path)
            return f"{LETTERS[severity]}-{self.prefix}{self.last}"


def note(code: str, severity: str, abstract: str, content: str, refs: list[str],
         markings=()) -> stix2.Note:  # fmt: skip
    created = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return stix2.Note(
        id=pycti.Note.generate_id(created, f"{code}\n{content}"),
        created=created,
        abstract=f"[{code}] {abstract}"[:250],
        content=content,
        created_by_ref=AUTHOR.id,
        object_refs=refs or [AUTHOR.id],  # a note must point at something
        labels=[LABEL, f"sev:{severity}"],
        object_marking_refs=list(markings),
        allow_custom=True,
    )


def post(api, n: stix2.Note) -> bool:
    """Import into OpenCTI (the labels exist: deploy/connector-user.sh creates them).
    -> whether OpenCTI took the note (pycti reports an unreachable OpenCTI the same way, #189)."""
    bundle = stix2.Bundle(objects=[AUTHOR, n], allow_custom=True).serialize()
    return n.id not in stix_import.import_bundle(api, bundle)
