"""Reports that arrived without linked objects but with a link to their source (OpenCTI's own
RSS ingestion, #15), oldest first, created at or after a point in time. An analyst's draft
without a source link is left alone, and so is any report labelled hex-no-links."""

OPT_OUT = "hex-no-links"

_QUERY = """query ReportsWithoutObjects($filters: FilterGroup, $after: ID) {
  reports(first: 200, after: $after, orderBy: created_at, orderMode: asc, filters: $filters) {
    edges { node { id name description created_at } }
    pageInfo { endCursor hasNextPage }
  }
}"""


_SOURCED = [
    {"key": ["externalReferences"], "values": [], "operator": "not_nil"},
    {"key": ["objectLabel"], "values": [OPT_OUT], "operator": "not_eq"},
]


def _group(*filters: dict) -> dict:
    return {"mode": "and", "filterGroups": [], "filters": list(filters)}


def filters(since: str) -> dict:
    return _group(
        {"key": ["objects"], "values": [], "operator": "nil"},
        *_SOURCED,
        # at or after: a report sharing the last one's timestamp is not skipped; the one
        # already done is looked at again, and is either linked by then or names nothing
        {"key": ["created_at"], "values": [since], "operator": "gte"},
    )


_FILTERS = filters("2026-01-01T00:00:00.000Z")  # sample for the compat check


def newer_than(client, since: str):
    """Yield report nodes created at or after `since` with no objects. `client` has .query."""
    after = None
    while True:
        page = client.query(_QUERY, {"filters": filters(since), "after": after})["data"]["reports"]
        yield from (e["node"] for e in page["edges"])
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def by_id(client, ids: list[str]) -> dict[str, dict]:
    """These reports (at most 200, one page), with objects or without, by id. One that is gone,
    not readable, labelled hex-no-links or without a source link is left out."""
    group = _group({"key": ["ids"], "values": ids}, *_SOURCED)
    page = client.query(_QUERY, {"filters": group, "after": None})["data"]["reports"]
    return {e["node"]["id"]: e["node"] for e in page["edges"]}
