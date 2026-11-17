"""Look back through stored data when a watchlist term with alert rules is added (#98).

Live alerts cover objects as they arrive; a term added later would never see what OpenCTI
already holds. On each watchlist read, every alerting term not checked before is searched for
among objects created in the last ALERT_BACKFILL_DAYS. OpenCTI's search is fuzzy, so each hit
is confirmed with the same matching as live alerts (rules.alerts), and the same alert keys keep
it to once per term and object. At most ALERT_BACKFILL_MAX alerts per term, so a common word
cannot flood a channel; the rest is counted in the log.
"""

from datetime import UTC, datetime, timedelta

from service_alerting import rules

PAGE = 500  # shortcut: only the newest 500 search hits per term are confirmed; page if needed

_QUERY = """query StoredMatches($search: String, $filters: FilterGroup, $first: Int) {
  stixCoreObjects(first: $first, search: $search, filters: $filters,
                  orderBy: created_at, orderMode: desc) {
    pageInfo { globalCount }
    edges { node {
      id standard_id entity_type representative { main secondary } objectLabel { value }
      objectMarking { standard_id } createdBy { standard_id }
      ... on StixDomainObject { confidence }
      ... on Report { report_types }
      ... on StixCyberObservable { x_opencti_score }
    } }
  }
}"""


def key(term) -> str:
    return f"{term.kind}:{term.value.lower()}"


def filters(since: str) -> dict:
    return {
        "mode": "and",
        "filterGroups": [],
        "filters": [{"key": ["created_at"], "values": [since], "operator": "gte"}],
    }


_FILTERS = filters("2026-01-01T00:00:00Z")  # sample for the compat check


def as_object(node: dict) -> dict:
    """A search hit in the shape rules.alerts reads (like a stream event's STIX object)."""
    rep = node.get("representative") or {}
    return {
        "id": node["standard_id"],
        "type": node["entity_type"],
        "name": rep.get("main"),
        "description": rep.get("secondary"),
        "labels": [x["value"] for x in node.get("objectLabel") or []],
        "object_marking_refs": [m["standard_id"] for m in node.get("objectMarking") or []],
        "created_by_ref": (node.get("createdBy") or {}).get("standard_id"),
        "confidence": node.get("confidence"),
        "report_types": node.get("report_types") or [],
        "extensions": {
            "opencti": {
                "id": node["id"],
                "type": node["entity_type"],
                "score": node.get("x_opencti_score"),
            },
        },  # fmt: skip
    }


def stored_alerts(client, term, days: int, now=None) -> tuple[list[rules.Alert], int]:
    """Alerts for stored objects naming `term`, newest first, and how many hits were searched."""
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).isoformat()
    page = client.query(_QUERY, {"search": term.value, "filters": filters(since), "first": PAGE})
    page = page["data"]["stixCoreObjects"]
    found = [a for e in page["edges"] for a in rules.alerts(as_object(e["node"]), [term])]
    return found, page["pageInfo"]["globalCount"]
