"""The reports: what they say, from OpenCTI's API. Page mechanics: layout.py.

- vulnerabilities: the CVE priority tiers of the CVE view (docs/runbooks/cve-view.md, #29):
  known exploited (KEV), likely exploited (EPSS >= 0.1), critical (CVSS >= 9), with counts and
  the newest of each. With detail, each listed CVE gets a block: scores, CISA's required action
  (the nvd-kev note), CWE, public exploit label, description, links and linked threats.
- asset: one watchlist term (D9): its rules, the recent reports that name it (confirmed with the
  shared matching, hex_common.textmatch), and the CVEs and countries those reports link.
"""

import re
from datetime import UTC, datetime, timedelta

from hex_common import settings, textmatch, watchlist
from hex_common.i18n import t
from service_reporting.layout import Report

_VULNS = """query ReportVulns($filters: FilterGroup, $first: Int) {
  vulnerabilities(first: $first, filters: $filters, orderBy: created, orderMode: desc) {
    pageInfo { globalCount }
    edges { node { name created x_opencti_cvss_base_score x_opencti_epss_score
                   objectMarking { standard_id } } }
  }
}"""

_DETAIL = """query ReportVulnsDetail($filters: FilterGroup, $first: Int) {
  vulnerabilities(first: $first, filters: $filters, orderBy: created, orderMode: desc) {
    pageInfo { globalCount }
    edges { node {
      name created description
      x_opencti_cvss_base_score x_opencti_cvss_base_severity x_opencti_cvss_vector_string
      x_opencti_epss_score x_opencti_epss_percentile x_opencti_cisa_kev x_opencti_cwe
      objectLabel { value }
      objectMarking { standard_id }
      externalReferences(first: 5) { pageInfo { globalCount } edges { node { url } } }
      notes(first: 100) { edges { node {
        attribute_abstract content objectMarking { standard_id } } } }
      stixCoreRelationships(first: 50, fromTypes: [
        "Intrusion-Set", "Threat-Actor", "Malware", "Campaign"]) {
        pageInfo { globalCount }
        edges { node { objectMarking { standard_id } from {
          ... on StixCoreObject { objectMarking { standard_id } }
          ... on IntrusionSet { name } ... on ThreatActor { name }
          ... on Malware { name } ... on Campaign { name } } } } }
    } }
  }
}"""
CISA_NOTE = (
    "CISA KEV: required action"  # the nvd-kev connector's note (connectors/nvd-kev, cisa.py)
)
EXPLOIT_LABEL = "exploit-public"  # set by the nvd-kev connector (exploits.py)
_CISA_FIELDS = {"Required action": "report.detail.action", "Due date": "report.detail.due",
                "Known ransomware campaign use": "report.detail.ransomware"}  # fmt: skip
_FIELD = re.compile(r"\*\*(.+?):\*\*\s*(.+)")
DESCRIPTION_MAX = 600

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

_REPORTS = """query ReportMentions($search: String, $filters: FilterGroup, $after: ID) {
  reports(first: 200, after: $after, search: $search, filters: $filters,
          orderBy: published, orderMode: desc) {
    pageInfo { endCursor hasNextPage }
    edges { node {
      name published description objectMarking { standard_id }
      objects(all: true, types: ["Vulnerability", "Country"]) { edges { node {
        ... on Vulnerability { entity_type name x_opencti_cvss_base_score x_opencti_cisa_kev
                               objectMarking { standard_id } }
        ... on Country { entity_type name objectMarking { standard_id } }
      } } }
    } }
  }
}"""


def _day(iso) -> str:
    return (iso or "")[:10]


def _marking(api, contents: list[list[str]]) -> tuple[str, list[str]]:
    """(footer marking, statements) for what a report shows: one list of marking ids per object.

    The strictest marking of each type (TLP, PAP, ...) wins; an object without a TLP counts as
    REPORT_MARKING. Statements (copyright lines) have no order, so all of them are kept.
    """
    default = settings.get("REPORT_MARKING", "") or "TLP:AMBER"
    defs = {d["standard_id"]: d for d in api.marking_definition.list(first=500)}
    if hidden := {i for ids in contents for i in ids} - defs.keys():
        raise RuntimeError(f"the reporting user cannot read these markings: {sorted(hidden)}")
    used = [[defs[i] for i in ids] for ids in contents]
    found = {d["standard_id"]: d for ds in used for d in ds}
    extra = []
    if not used or any(all(d["definition_type"] != "TLP" for d in ds) for ds in used):
        known = {i: d for i, d in defs.items() if d["definition"] == default}
        found |= known
        extra = [] if known else [default]  # an own text, no OpenCTI marking: shown as it is
    statements, ordered = set(), {}
    for d in found.values():
        if d["definition_type"].lower() == "statement":
            statements.add(d["definition"])
        else:
            ordered.setdefault(d["definition_type"], []).append(d)
    marks = []
    for kind in sorted(ordered, key=lambda k: (k != "TLP", k)):
        top = max(d["x_opencti_order"] or 0 for d in ordered[kind])  # a tie keeps every one
        marks += sorted(
            d["definition"] for d in ordered[kind] if (d["x_opencti_order"] or 0) == top
        )
    return ", ".join(marks + extra), sorted(statements)


def _ids(node: dict) -> list[str]:
    # [...]: a query that does not ask for the markings must fail, not under-mark the report
    return [m["standard_id"] for m in node["objectMarking"] or []]


def _statements(r: Report, statements: list[str], lang: str) -> None:
    if statements:
        r.heading(t("report.statements", lang), 11)
        for text in statements:
            r.para(text, 8)


def _cisa_note(node: dict) -> dict:
    for e in node.get("notes", {}).get("edges", []):
        if e["node"].get("attribute_abstract") == CISA_NOTE:
            return e["node"]
    return {}


def _threats(node: dict) -> list[dict]:
    """The linked threats' relationships whose other end we show by name."""
    edges = node.get("stixCoreRelationships", {}).get("edges", [])
    return [e["node"] for e in edges if (e["node"].get("from") or {}).get("name")]


def _shown(conn: dict, lang: str) -> str:
    """ "5 of 9 shown" when a connection holds more than was read, else ""."""
    total, shown = conn.get("pageInfo", {}).get("globalCount", 0), len(conn.get("edges", []))
    return t("report.shown", lang, shown=shown, total=total) if total > shown else ""


def cisa_action(node: dict) -> dict[str, str]:
    """The required action, due date and ransomware use from the CVE's CISA KEV note."""
    found = (_FIELD.match(x) for x in (_cisa_note(node).get("content") or "").splitlines())
    return {_CISA_FIELDS[m[1]]: m[2] for m in found if m and m[1] in _CISA_FIELDS}


def _detail(r: Report, n: dict, lang: str) -> None:
    def yes_no(flag: bool) -> str:
        return t("report.yes" if flag else "report.no", lang)

    r.heading(n["name"], 11)
    cvss = " ".join(str(v) for v in (n.get("x_opencti_cvss_base_score"),
                                     n.get("x_opencti_cvss_base_severity")) if v)  # fmt: skip
    r.row(t("report.col.cvss", lang), cvss)
    r.row(t("report.detail.vector", lang), n.get("x_opencti_cvss_vector_string"))
    epss, pct = n.get("x_opencti_epss_score"), n.get("x_opencti_epss_percentile")
    if epss is not None and pct is not None:
        epss = f"{epss} ({t('report.detail.percentile', lang, p=round(pct * 100))})"
    r.row(t("report.col.epss", lang), epss)
    action = cisa_action(n)
    r.row(t("report.col.kev", lang), yes_no(bool(n.get("x_opencti_cisa_kev"))))
    for key, value in action.items():
        r.row(t(key, lang), value)
    r.row(t("report.detail.cwe", lang), ", ".join(n.get("x_opencti_cwe") or []))
    labels = {x["value"] for x in n.get("objectLabel") or []}
    r.row(t("report.detail.exploit", lang), yes_no(EXPLOIT_LABEL in labels))
    threats = ", ".join(sorted({x["from"]["name"] for x in _threats(n)}))
    if more := _shown(n.get("stixCoreRelationships", {}), lang):
        threats += f" ({more})"
    r.row(t("report.detail.threats", lang), threats)
    r.row(t("report.col.added", lang), _day(n.get("created")))
    text = (n.get("description") or "").strip()
    if text:
        r.para(text if len(text) <= DESCRIPTION_MAX else text[:DESCRIPTION_MAX].rstrip() + "...", 9)
    for e in n.get("externalReferences", {}).get("edges", []):
        if e["node"].get("url"):
            r.para(e["node"]["url"], 8)
    if more := _shown(n.get("externalReferences", {}), lang):
        r.para(f"{t('report.detail.links', lang)}: {more}", 8)


def vulnerabilities(api, lang: str, top: int, detail: bool = False) -> Report:
    query = _DETAIL if detail else _VULNS
    pages = {k: api.query(query, {"filters": f, "first": top})["data"]["vulnerabilities"]
             for k, f in TIERS.items()}  # fmt: skip
    contents = []
    for n in (e["node"] for page in pages.values() for e in page["edges"]):
        contents.append(_ids(n))
        if note := _cisa_note(n):
            contents.append(_ids(note))
        for rel in _threats(n):
            contents += [_ids(rel), _ids(rel["from"])]
    marking, statements = _marking(api, contents)
    r = Report(t("report.vulns.title", lang), marking, lang)
    r.heading(t("report.vulns.title", lang), 16)
    r.para(t("report.vulns.intro", lang))
    for k, page in pages.items():
        r.row(t(k, lang), page["pageInfo"]["globalCount"], label_w=120)
    heads = [t("report.col.cve", lang), t("report.col.cvss", lang),
             t("report.col.epss", lang), t("report.col.added", lang)]  # fmt: skip
    for k, page in pages.items():
        nodes = [e["node"] for e in page["edges"]]
        if detail:
            r.heading(t("report.detail.newest", lang, tier=t(k, lang), n=top))
            if not nodes:
                r.para(t("report.none", lang))
            for n in nodes:
                _detail(r, n, lang)
            continue
        r.heading(t("report.vulns.newest", lang, tier=t(k, lang), n=top))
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
    _statements(r, statements, lang)
    return r


def asset(api, value: str, lang: str, days: int) -> Report:
    terms = [x for x in watchlist.read(api) if x.value.lower() == value.lower()]
    term = terms[0] if terms else watchlist.Term("keyword", value)
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    flt = {"mode": "and", "filterGroups": [],
           "filters": [{"key": ["created_at"], "values": [since], "operator": "gte"}]}  # fmt: skip
    nodes, after = [], None
    while True:
        page = api.query(_REPORTS, {"search": value, "filters": flt, "after": after})["data"]
        nodes += [e["node"] for e in page["reports"]["edges"]]
        if not page["reports"]["pageInfo"]["hasNextPage"]:
            break
        after = page["reports"]["pageInfo"]["endCursor"]
    named = [
        n for n in nodes if textmatch.hits(f"{n['name']}\n{n.get('description') or ''}", [term])
    ]
    linked = [o["node"] for n in named for o in n["objects"]["edges"] if o["node"]]
    cves = {o["name"]: o for o in linked if o.get("entity_type") == "Vulnerability"}
    places = sorted({o["name"] for o in linked if o.get("entity_type") == "Country"})
    contents = [list(x.markings) for x in terms or [term]] + [_ids(n) for n in named]
    contents += [_ids(o) for o in linked if o.get("name")]
    marking, statements = _marking(api, contents)
    r = Report(t("report.asset.title", lang, term=term.value), marking, lang)
    r.heading(t("report.asset.title", lang, term=term.value), 16)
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
    _statements(r, statements, lang)
    return r
