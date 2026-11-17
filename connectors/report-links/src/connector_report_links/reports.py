"""Reports that arrived without linked objects (e.g. OpenCTI's own RSS ingestion, #15), oldest
first, created after a point in time, so each one is looked at once."""

_QUERY = """query ReportsWithoutObjects($filters: FilterGroup, $after: ID) {
  reports(first: 200, after: $after, orderBy: created_at, orderMode: asc, filters: $filters) {
    edges { node { id name description created_at } }
    pageInfo { endCursor hasNextPage }
  }
}"""


def filters(since: str) -> dict:
    return {
        "mode": "and",
        "filterGroups": [],
        "filters": [
            {"key": ["objects"], "values": [], "operator": "nil"},
            {"key": ["created_at"], "values": [since], "operator": "gt"},
        ],
    }


_FILTERS = filters("2026-01-01T00:00:00.000Z")  # sample for the compat check


def newer_than(client, since: str):
    """Yield report nodes created after `since` with no objects. `client` has .query."""
    after = None
    while True:
        page = client.query(_QUERY, {"filters": filters(since), "after": after})["data"]["reports"]
        yield from (e["node"] for e in page["edges"])
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]
