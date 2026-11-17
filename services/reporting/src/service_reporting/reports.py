"""The reports: what they say, from OpenCTI's API. Page mechanics: layout.py.

- vulnerabilities: the CVE priority tiers of the CVE view (docs/runbooks/cve-view.md, #29):
  known exploited (KEV), likely exploited (EPSS >= 0.1), critical (CVSS >= 9), with counts and
  the newest of each.
- asset: one watchlist term (D9): its rules, the recent reports that name it (confirmed with the
  shared matching, hex_common.textmatch), and the CVEs and countries those reports link.
"""

from datetime import UTC, datetime, timedelta

from hex_common import textmatch, watchlist
from hex_common.i18n import t
from service_reporting.layout import Report

_VULNS = """query ReportVulns($filters: FilterGroup, $first: Int) {
  vulnerabilities(first: $first, filters: $filters, orderBy: created, orderMode: desc) {
    pageInfo { globalCount }
    edges { node { name created x_opencti_cvss_base_score x_opencti_epss_score } }
  }
}"""

_KEV = {"key": ["x_opencti_cisa_kev"], "values": ["true"]}
_NOT_KEV = {"key": ["x_opencti_cisa_kev"], "values": ["true"], "operator": "not_eq"}
TIERS = {
    "report.vulns.tier1": {"mode": "and", "filterGroups": [], "filters": [_KEV]},
    "report.vulns.tier2": {"mode": "and", "filterGroups": [], "filters": [
        _NOT_KEV, {"key": ["x_opencti_epss_score"], "values": ["0.1"], "operator": "gte"}]},
    "report.vulns.tier3": {"mode": "and", "filters": [
        _NOT_KEV, {"key": ["x_opencti_cvss_base_score"], "values": ["9"], "operator": "gte"}],
        "filterGroups": [{"mode": "or", "filterGroups": [], "filters": [
            {"key": ["x_opencti_epss_score"], "values": ["0.1"], "operator": "lt"},
            {"key": ["x_opencti_epss_score"], "values": [], "operator": "nil"}]}]},
}  # fmt: skip

_SAMPLE_TIER = TIERS["report.vulns.tier3"]  # the most complex tier filter, for the compat check
_SINCE_2026 = {"key": ["created_at"], "values": ["2026-01-01T00:00:00Z"], "operator": "gte"}
_SAMPLE_SINCE = {"mode": "and", "filterGroups": [], "filters": [_SINCE_2026]}

_REPORTS = """query ReportMentions($search: String, $filters: FilterGroup) {
  reports(first: 200, search: $search, filters: $filters, orderBy: published, orderMode: desc) {
    edges { node {
      name published description
      objects(first: 100, types: ["Vulnerability", "Country"]) { edges { node {
        ... on Vulnerability { entity_type name x_opencti_cvss_base_score x_opencti_cisa_kev }
        ... on Country { entity_type name }
      } } }
    } }
  }
}"""


def _day(iso) -> str:
    return (iso or "")[:10]


def vulnerabilities(api, lang: str, top: int) -> Report:
    r = Report(t("report.vulns.title", lang), lang)
    r.heading(t("report.vulns.title", lang), 16)
    r.para(t("report.vulns.intro", lang))
    pages = {k: api.query(_VULNS, {"filters": f, "first": top})["data"]["vulnerabilities"]
             for k, f in TIERS.items()}  # fmt: skip
    for k, page in pages.items():
        r.row(t(k, lang), page["pageInfo"]["globalCount"], label_w=120)
    heads = [t("report.col.cve", lang), t("report.col.cvss", lang),
             t("report.col.epss", lang), t("report.col.added", lang)]  # fmt: skip
    for k, page in pages.items():
        r.heading(t("report.vulns.newest", lang, tier=t(k, lang), n=top))
        nodes = [e["node"] for e in page["edges"]]
        rows = [
            [
                n["name"],
                n["x_opencti_cvss_base_score"],
                n["x_opencti_epss_score"],
                _day(n["created"]),
            ]
            for n in nodes
        ]
        r.table(heads, rows, [50, 30, 30, 40])
    return r


def asset(api, value: str, lang: str, days: int) -> Report:
    terms = [x for x in watchlist.read(api) if x.value.lower() == value.lower()]
    term = terms[0] if terms else watchlist.Term("keyword", value)
    r = Report(t("report.asset.title", lang, term=term.value), lang)
    r.heading(t("report.asset.title", lang, term=term.value), 16)
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    flt = {"mode": "and", "filterGroups": [],
           "filters": [{"key": ["created_at"], "values": [since], "operator": "gte"}]}  # fmt: skip
    found = api.query(_REPORTS, {"search": value, "filters": flt})["data"]["reports"]["edges"]
    nodes = [e["node"] for e in found]
    named = [
        n for n in nodes if textmatch.hits(f"{n['name']}\n{n.get('description') or ''}", [term])
    ]
    linked = [o["node"] for n in named for o in n["objects"]["edges"] if o["node"]]
    cves = {o["name"]: o for o in linked if o.get("entity_type") == "Vulnerability"}
    places = sorted({o["name"] for o in linked if o.get("entity_type") == "Country"})
    r.row(t("report.asset.term", lang), f"{t('report.kind.' + term.kind, lang)}: {term.value}")
    r.row(t("report.asset.on_watchlist", lang), t("report.yes" if terms else "report.no", lang))
    r.row(t("report.asset.alerts", lang), ", ".join(sorted(term.alerts)))
    r.row(t("report.asset.period", lang), t("report.asset.days", lang, days=days))
    r.row(t("report.asset.reports", lang), len(named))
    r.row(t("report.asset.countries", lang), ", ".join(places))
    r.heading(t("report.asset.reports", lang))
    r.table([t("report.col.date", lang), t("report.col.report", lang)],
            [[_day(n["published"]), n["name"]] for n in named], [30, 152])  # fmt: skip
    r.heading(t("report.asset.cves", lang))
    by_cvss = sorted(cves.values(), key=lambda c: -(c.get("x_opencti_cvss_base_score") or 0))
    rows = [
        [c["name"], c.get("x_opencti_cvss_base_score"),
         t("report.yes" if c.get("x_opencti_cisa_kev") else "report.no", lang)]
        for c in by_cvss
    ]  # fmt: skip
    r.table([t("report.col.cve", lang), t("report.col.cvss", lang), t("report.col.kev", lang)],
            rows, [60, 40, 40])  # fmt: skip
    return r
