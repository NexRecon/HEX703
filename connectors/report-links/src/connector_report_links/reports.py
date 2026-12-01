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


def filters(since: str, unlinked: bool = True) -> dict:
    return {
        "mode": "and",
        "filterGroups": [],
        "filters": [
            *([{"key": ["objects"], "values": [], "operator": "nil"}] if unlinked else []),
            {"key": ["externalReferences"], "values": [], "operator": "not_nil"},
            {"key": ["objectLabel"], "values": [OPT_OUT], "operator": "not_eq"},
            # at or after: a report sharing the last one's timestamp is not skipped; the one
            # already done is looked at again, and is either linked by then or names nothing
            {"key": ["created_at"], "values": [since], "operator": "gte"},
        ],
    }


_FILTERS = filters("2026-01-01T00:00:00.000Z")  # sample for the compat check


def newer_than(client, since: str, unlinked: bool = True):
    """Yield report nodes created at or after `since`, by default only those with no objects.
    `client` has .query."""
    after = None
    while True:
        page = client.query(_QUERY, {"filters": filters(since, unlinked), "after": after})
        page = page["data"]["reports"]
        yield from (e["node"] for e in page["edges"])
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def one(client, report_id: str, created_at: str):
    """The report (it may have objects by now), None when it is gone or labelled hex-no-links."""
    for r in newer_than(client, created_at, unlinked=False):
        if r["id"] == report_id:
            return r
        if r["created_at"] > created_at:
            return None
    return None
