"""Which CVEs to look up: CISA KEV entries in OpenCTI with no CVSS score (v3 or v2).

The CVE connector imports only recent CVEs (CVE_MAX_DATE_RANGE), so an old CVE that CISA puts
on the KEV list arrives from the kev connector with no score, CWE or advisory links (#77).
"""

_QUERY = """query KevWithoutCvss($filters: FilterGroup, $after: ID) {
  vulnerabilities(first: 500, after: $after, filters: $filters) {
    edges { node { name } }
    pageInfo { endCursor hasNextPage }
  }
}"""

_FILTERS = {
    "mode": "and",
    "filterGroups": [],
    "filters": [
        {"key": ["x_opencti_cisa_kev"], "values": ["true"]},
        {"key": ["x_opencti_cvss_base_score"], "values": [], "operator": "nil"},
        {"key": ["x_opencti_cvss_v2_base_score"], "values": [], "operator": "nil"},
    ],
}


def missing(client) -> list[str]:
    """CVE ids. `client` is a pycti OpenCTIApiClient (anything with .query)."""
    names, after = [], None
    while True:
        page = client.query(_QUERY, {"filters": _FILTERS, "after": after})["data"]
        page = page["vulnerabilities"]
        names += [e["node"]["name"] for e in page["edges"] if e["node"]["name"].startswith("CVE-")]
        if not page["pageInfo"]["hasNextPage"]:
            return names
        after = page["pageInfo"]["endCursor"]
