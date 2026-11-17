"""The watchlist (D9): OpenCTI objects labelled hex-watch; alert rules are further labels.

How analysts add terms: docs/watchlist.md.
"""

import logging
from dataclasses import dataclass

WATCH_LABEL = "hex-watch"

# OpenCTI entity type -> watchlist term kind.
KINDS = {
    "Domain-Name": "domain",
    "Email-Addr": "email",
    "Individual": "person",
    "Organization": "organization",
    "Tool": "tool",
    "Software": "product",
    "Text": "keyword",
}

# objectLabel takes label values on the pinned release (checked on 7.261109.0).
_QUERY = """query Watchlist($filters: FilterGroup, $after: ID) {
  stixCoreObjects(first: 500, after: $after, filters: $filters) {
    edges { node { entity_type representative { main } objectLabel { value }
                   objectMarking { standard_id } } }
    pageInfo { endCursor hasNextPage }
  }
}"""

_FILTERS = {
    "mode": "and",
    "filterGroups": [],
    "filters": [
        {"key": ["objectLabel"], "values": [WATCH_LABEL]},
        {"key": ["entity_type"], "values": list(KINDS)},
    ],
}

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Term:
    kind: str  # a value of KINDS
    value: str  # domain, address, name or keyword as shown in OpenCTI
    alerts: frozenset[str] = frozenset()  # channels from alert:<channel> labels
    min_score: int | None = None  # from a min-score:<0-100> label
    severity: str = "medium"  # from a severity:<critical|high|medium> label (#17)
    markings: tuple[str, ...] = ()  # the term's own markings: whatever names it carries them too


SEVERITIES = ("medium", "high", "critical")  # lowest first


def parse(node: dict) -> Term:
    """One stixCoreObjects node -> Term. Bad rule labels are logged and ignored."""
    alerts, scores, severities = set(), [], []
    for label in node["objectLabel"]:
        key, _, arg = label["value"].strip().lower().partition(":")
        if key == "alert" and arg:
            alerts.add(arg)
        elif key == "min-score":
            if arg.isascii() and arg.isdigit() and int(arg) <= 100:  # "²".isdigit() is True
                scores.append(int(arg))
            else:
                log.warning("ignoring label %r: min-score takes 0-100", label["value"])
        elif key == "severity":
            if arg in SEVERITIES:
                severities.append(SEVERITIES.index(arg))
            else:
                log.warning("ignoring label %r: severity takes %s", label["value"], SEVERITIES)
    # Several min-score labels: the lowest wins, so a term never alerts less than asked; several
    # severity labels: the highest wins, for the same reason.
    return Term(
        kind=KINDS[node["entity_type"]],
        value=node["representative"]["main"],
        alerts=frozenset(alerts),
        min_score=min(scores, default=None),
        severity=SEVERITIES[max(severities, default=0)],
        markings=tuple(m["standard_id"] for m in node.get("objectMarking") or ()),
    )


def read(client) -> list[Term]:
    """All watchlist terms. `client` is a pycti OpenCTIApiClient (anything with .query)."""
    terms, after = [], None
    while True:
        result = client.query(_QUERY, {"filters": _FILTERS, "after": after})
        page = result["data"]["stixCoreObjects"]
        terms += [parse(e["node"]) for e in page["edges"] if e["node"]["representative"]["main"]]
        if not page["pageInfo"]["hasNextPage"]:
            return terms
        after = page["pageInfo"]["endCursor"]
