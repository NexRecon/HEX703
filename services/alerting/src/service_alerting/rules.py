"""What raises an alert: a new OpenCTI object that names a watchlist term with alert rules.

The rules are labels on the term in OpenCTI (D9, docs/watchlist.md): `alert:<channel>` names
who gets it (channels.py), `min-score:<0-100>` the lowest score that alerts. A term without an
`alert:` label is watched (and scored by connectors) but raises nothing. The object's text
(name, description, value, aliases) is matched like the Telegram collector matches messages
(hex_common.textmatch: whole words, Arabic-aware, domains with their subdomains).
"""

from dataclasses import dataclass

import pycti

from hex_common import textmatch
from hex_common.watchlist import WATCH_LABEL

ALERT_LABEL = "hex-alert"  # on the alert notes (record.py)
AUTHOR_ID = pycti.Identity.generate_id("HEX703", "organization")  # their author (record.py)
# Ransomware victim posts (#70): the official ransomware.live connector writes a Report of this
# type per victim, plus the victim's Organization; the report alerts, with its context.
VICTIM_REPORT = "ransomware-report"
RANSOMWARE_LIVE = pycti.Identity.generate_id("Ransomware.Live", "organization")

_TEXT_FIELDS = ("name", "description", "value", "x_opencti_description", "display_name",
                "account_login", "user_id", "path")  # fmt: skip


@dataclass(frozen=True)
class Alert:
    key: str  # term + object: the same pair alerts once
    term: str  # "kind 'value'"
    channels: tuple[str, ...]
    object_type: str
    object_name: str
    object_id: str  # OpenCTI internal id, for the link
    score: int | None
    severity: str = "medium"  # from the term's severity:<level> label (#17)
    kind: str = "keyword"  # the term's kind, the only thing Telegram is told about it
    stix_id: str = ""  # the object's STIX id: the OpenCTI note about the alert points at it
    markings: tuple[str, ...] = ()  # the object's markings: the note carries the same
    victim: bool = False  # a ransomware victim post (#70): always critical


def _ext(obj: dict) -> dict:
    """OpenCTI's extensions merged: an observable carries two, and its labels are in the
    second (checked on 7.261109.0); the first one's values win."""
    merged = {}
    for ext in reversed(list((obj.get("extensions") or {}).values())):
        merged |= {k: v for k, v in (ext or {}).items() if v is not None}
    return merged


def _labels(obj: dict) -> set[str]:
    exts = (obj.get("extensions") or {}).values()
    found = list(obj.get("labels") or []) + [x for e in exts for x in (e or {}).get("labels") or []]
    return {x.lower() for x in found}


def text(obj: dict) -> str:
    parts = [str(obj[f]) for f in _TEXT_FIELDS if obj.get(f)]
    parts += obj.get("aliases") or obj.get("x_opencti_aliases") or []
    return "\n".join(parts)


def score(obj: dict) -> int | None:
    s = _ext(obj).get("score")
    if s is None:
        s = obj.get("x_opencti_score", obj.get("confidence"))
    return s if isinstance(s, int) else None


def alerts(obj: dict, terms) -> list[Alert]:
    """Alerts this object raises. Watchlist objects themselves raise none, and neither do the
    alert notes this service writes (they name the term: each would raise the next, forever)."""
    if {WATCH_LABEL, ALERT_LABEL} & set(_labels(obj)) or obj.get("created_by_ref") == AUTHOR_ID:
        return []  # the author too: a note stored without its label must not loop either
    by_rl = obj.get("created_by_ref") == RANSOMWARE_LIVE
    victim_org = by_rl and obj.get("type") == "identity"
    # a victim: ransomware.live's victim report, organization or domain, never another author's
    victim = by_rl and (
        VICTIM_REPORT in [x.lower() for x in obj.get("report_types") or ()]
        or victim_org
        or obj.get("type") in ("domain-name", "hostname", "url")
    )
    body = text(obj)
    if not body:
        return []
    ext, s = _ext(obj), score(obj)
    found = []
    for t in textmatch.hits(body, [t for t in terms if t.alerts]):
        if t.min_score is not None and (s is None or s < t.min_score):
            continue
        if victim_org and textmatch.hits(obj.get("name") or "", [t]):
            continue  # the victim report's title names it too and alerts, once
        found.append(
            Alert(
                key=f"{t.kind}:{t.value.lower()}|{obj['id']}",
                term=f"{t.kind} '{t.value}'",
                channels=tuple(sorted(t.alerts)),
                object_type=ext.get("type") or obj.get("type", ""),
                object_name=(obj.get("name") or obj.get("value") or obj["id"])[:200],
                object_id=ext.get("id") or obj["id"],
                score=s,
                severity="critical" if victim else t.severity,  # named on a leak site
                kind=t.kind,
                stix_id=obj["id"],
                # the object's and the term's: the note names both
                markings=tuple(sorted({*(obj.get("object_marking_refs") or ()), *t.markings})),
                victim=victim,
            )
        )
    return found
