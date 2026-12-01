import pytest
from graphql import parse
from pypdf import PdfReader

from service_reporting import reports
from service_reporting.layout import Report

MARKINGS = [
    {"standard_id": i, "definition_type": kind, "definition": text, "x_opencti_order": order}
    for i, kind, text, order in [
        ("clear", "TLP", "TLP:CLEAR", 1), ("green", "TLP", "TLP:GREEN", 2),
        ("amber", "TLP", "TLP:AMBER", 3), ("strict", "TLP", "TLP:AMBER+STRICT", 4),
        ("red", "TLP", "TLP:RED", 5), ("pap-red", "PAP", "PAP:RED", 4),
        ("mitre", "statement", "Copyright MITRE", 0), ("cap", "Statement", "Capital S", 0),
        ("hr", "ACME", "ACME:HR", 0), ("legal", "ACME", "ACME:LEGAL", 0),
    ]
]  # fmt: skip


class Markings:
    def list(self, **kw):
        return MARKINGS


class Api:
    marking_definition = Markings()


def marked(*ids):
    return [{"standard_id": i} for i in ids]


def pages(report, tmp_path):
    """The text of each page of the PDF, as a reader sees it."""
    return [p.extract_text() for p in PdfReader(report.save(tmp_path / "r.pdf")).pages]


class Spy:
    def __init__(self, monkeypatch):
        self.rows, self.tables = [], []
        monkeypatch.setattr(
            Report, "row", lambda s, label, value, label_w=50: self.rows.append((label, value))
        )  # noqa: E501
        monkeypatch.setattr(
            Report, "table", lambda s, heads, rows, widths: self.tables.append(rows)
        )  # noqa: E501


class VulnApi(Api):
    def __init__(self):
        self.calls = []

    def query(self, q, v):
        self.calls.append(v)
        n = len(self.calls)
        edges = [{"node": {"name": f"CVE-2026-000{n}", "created": "2026-11-10T00:00:00Z",
                           "x_opencti_cvss_base_score": 9.8, "x_opencti_epss_score": 0.5,
                           "objectMarking": []}}]  # fmt: skip  # noqa: E501
        return {"data": {"vulnerabilities": {"pageInfo": {"globalCount": n * 10}, "edges": edges}}}


def test_vulnerability_tiers_use_the_cve_view_filters(monkeypatch):
    spy, api = Spy(monkeypatch), VulnApi()
    reports.vulnerabilities(api, "en", 25)
    keys = [
        [(f["key"][0], f.get("operator", "eq"), f["values"]) for f in c["filters"]["filters"]]
        for c in api.calls
    ]  # noqa: E501
    assert keys[0] == [("x_opencti_cisa_kev", "eq", ["true"])]
    assert keys[1] == [
        ("x_opencti_cisa_kev", "not_eq", ["true"]),
        ("x_opencti_epss_score", "gte", ["0.1"]),
    ]  # noqa: E501
    assert keys[2] == [
        ("x_opencti_cisa_kev", "not_eq", ["true"]),
        ("x_opencti_cvss_base_score", "gte", ["9"]),
    ]  # noqa: E501
    assert [f["operator"] for f in api.calls[2]["filters"]["filterGroups"][0]["filters"]] == [
        "lt",
        "nil",
    ]  # noqa: E501
    assert [v for _, v in spy.rows] == [10, 20, 30]
    assert spy.tables[0] == [["CVE-2026-0001", 9.8, 0.5, "2026-11-10"]]


class AssetApi(Api):
    def query(self, q, v):
        if "Watchlist" in q:
            node = {"entity_type": "Domain-Name", "representative": {"main": "example.com"},
                    "objectLabel": [{"value": "hex-watch"}, {"value": "alert:soc"}]}  # fmt: skip
            return {
                "data": {
                    "stixCoreObjects": {
                        "edges": [{"node": node}],
                        "pageInfo": {"hasNextPage": False},
                    }
                }
            }  # noqa: E501

        def cve(n, s, k):
            return {
                "node": {
                    "entity_type": "Vulnerability",
                    "name": n,
                    "x_opencti_cvss_base_score": s,
                    "x_opencti_cisa_kev": k,
                    "objectMarking": [],
                }
            }  # noqa: E731

        reps = [
            {"name": "Leak at vpn.example.com", "objectMarking": [], "published": "2026-11-12T00:00:00Z", "description": None,  # noqa: E501
             "objects": {"edges": [cve("CVE-1", 5.0, False), cve("CVE-2", 9.8, True),
                                   {"node": {"entity_type": "Country", "name": "Syria",
                                            "objectMarking": []}}]}},
            {"name": "Examples of commerce", "objectMarking": [], "published": "2026-11-11T00:00:00Z", "description": "fuzzy hit only",  # noqa: E501
             "objects": {"edges": [cve("CVE-3", 10.0, False)]}},
            {"name": "Again example.com", "objectMarking": [],
             "published": "2026-11-10T00:00:00Z", "description": "",
             "objects": {"edges": [cve("CVE-2", 9.8, True), {"node": {}}]}},
        ]  # fmt: skip
        # one report per page: the first page is never all there is
        i = int(v["after"] or 0)
        info = {"hasNextPage": i + 1 < len(reps), "endCursor": str(i + 1)}
        return {"data": {"reports": {"pageInfo": info, "edges": [{"node": reps[i]}]}}}


def test_asset_report_keeps_reports_that_really_name_the_term(monkeypatch):
    spy = Spy(monkeypatch)
    reports.asset(AssetApi(), "EXAMPLE.COM", "en", 30)
    rows = dict(spy.rows)
    assert rows["Term"] == "domain: example.com" and rows["On the watchlist"] == "yes"
    assert rows["Alert channels"] == "soc" and rows["Reports naming it"] == 2
    assert rows["Countries in those reports"] == "Syria"
    reports_rows, cve_rows = spy.tables
    assert [r[1] for r in reports_rows] == ["Leak at vpn.example.com", "Again example.com"]
    assert cve_rows == [["CVE-2", 9.8, "yes"], ["CVE-1", 5.0, "no"]]  # once each, by CVSS


def test_a_term_not_on_the_watchlist_is_reported_as_a_keyword(monkeypatch):
    spy = Spy(monkeypatch)

    class Empty(AssetApi):
        def query(self, q, v):
            if "Watchlist" in q:
                return {
                    "data": {"stixCoreObjects": {"edges": [], "pageInfo": {"hasNextPage": False}}}
                }  # noqa: E501
            return {"data": {"reports": {"pageInfo": {"hasNextPage": False}, "edges": []}}}

    reports.asset(Empty(), "acme", "en", 30)
    assert dict(spy.rows)["Term"] == "keyword: acme" and dict(spy.rows)["On the watchlist"] == "no"


class DetailSpy(Spy):
    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.heads, self.paras = [], []
        monkeypatch.setattr(Report, "heading", lambda s, text, size=13: self.heads.append(text))
        monkeypatch.setattr(Report, "para", lambda s, text, size=10: self.paras.append(text))


KEV_NOTE = (
    "**CVE-2026-1**\n\n**Required action:** Apply vendor fixes.\n\n**Due date:** 2026-11-26\n\n"
    "**Known ransomware campaign use:** Unknown\n\n**Added to KEV:** 2026-11-23"
)


class DetailApi(Api):
    def __init__(self):
        self.calls = []

    def query(self, q, v):
        self.calls.append((q, v))
        full = {
            "name": "CVE-2026-1", "objectMarking": [],
            "created": "2026-11-20T00:00:00Z", "description": "x" * 700,
            "x_opencti_cvss_base_score": 9.8, "x_opencti_cvss_base_severity": "CRITICAL",
            "x_opencti_cvss_vector_string": "CVSS:3.1/AV:N", "x_opencti_epss_score": 0.5,
            "x_opencti_epss_percentile": 0.97, "x_opencti_cisa_kev": True,
            "x_opencti_cwe": ["CWE-24"], "objectLabel": [{"value": "exploit-public"}],
            "externalReferences": {"edges": [{"node": {"url": "https://nvd.example/1"}}]},
            "notes": {"edges": [{"node": {"attribute_abstract": "Other",
                                          "content": "**Due date:** no"}},
                                {"node": {"attribute_abstract": "CISA KEV: required action",
                                          "content": KEV_NOTE, "objectMarking": []}}]},
            "stixCoreRelationships": {"edges": [{"node": {"objectMarking": [], "from": {"name": "APT-X",
                                                                              "objectMarking": []}}},
                                                {"node": {"from": {}}}, {"node": {"from": None}}]},
        }  # fmt: skip
        bare = {
            "name": "CVE-2026-2",
            "created": None,
            "objectMarking": [],
        }  # a CVE that has none of the details yet
        edges = [{"node": full}, {"node": bare}] if len(self.calls) == 1 else []
        return {"data": {"vulnerabilities": {"pageInfo": {"globalCount": 5}, "edges": edges}}}


def test_detail_report_gives_each_cve_its_block(monkeypatch):
    spy, api = DetailSpy(monkeypatch), DetailApi()
    reports.vulnerabilities(api, "en", 10, detail=True)
    assert [v["first"] for _, v in api.calls] == [10, 10, 10]
    assert [v["filters"] for _, v in api.calls] == list(reports.TIERS.values())
    assert "x_opencti_epss_percentile" in api.calls[0][0]
    rows = spy.rows[3:]  # after the three tier counts
    first = dict(rows[: [label for label, _ in rows].index("Added") + 1])
    assert first["CVSS"] == "9.8 CRITICAL" and first["EPSS"] == "0.5 (higher than 97% of CVEs)"
    assert (
        first["Known exploited"] == "yes" and first["CISA required action"] == "Apply vendor fixes."
    )
    assert first["CISA due date"] == "2026-11-26" and first["Used by ransomware"] == "Unknown"
    assert first["Weakness (CWE)"] == "CWE-24" and first["Public exploit"] == "yes"
    assert first["Linked threats"] == "APT-X"
    assert spy.paras[1] == "x" * 600 + "..." and "https://nvd.example/1" in spy.paras
    assert "CVE-2026-1" in spy.heads and "CVE-2026-2" in spy.heads
    second = dict(rows[[label for label, _ in rows].index("Added") + 1 :])
    assert second["Known exploited"] == "no" and second["Public exploit"] == "no"
    assert "CISA due date" not in second  # no note, no CISA rows
    assert spy.tables == []  # detail mode prints blocks, not tables
    assert spy.paras.count("Nothing found.") == 2  # the two empty tiers say so


def test_cisa_action_reads_only_the_kev_note():
    assert reports.cisa_action({"notes": {"edges": []}}) == {}
    assert reports.cisa_action({}) == {}


@pytest.mark.parametrize(
    "contents, footer",
    [
        ([["clear"], ["green"]], "TLP:GREEN"),
        ([["clear"], ["strict"], ["amber"]], "TLP:AMBER+STRICT"),
        ([["clear", "pap-red"], ["clear"]], "TLP:CLEAR, PAP:RED"),
        ([["clear"], []], "TLP:AMBER"),  # no marking: the default
        ([["clear"], ["pap-red"]], "TLP:AMBER, PAP:RED"),  # no TLP: the default
        ([["red"], []], "TLP:RED"),  # the default never lowers it
        ([], "TLP:AMBER"),
        ([["clear", "hr"], ["clear", "legal"]], "TLP:CLEAR, ACME:HR, ACME:LEGAL"),  # a tie
    ],
)
def test_the_strictest_marking_of_the_content_wins(monkeypatch, contents, footer):
    monkeypatch.setenv("REPORT_MARKING", "TLP:AMBER")
    assert reports._marking(Api(), contents) == (footer, [])


def test_an_own_default_text_is_shown_next_to_the_content_marking(monkeypatch):
    monkeypatch.setenv("REPORT_MARKING", "INTERNAL")
    assert reports._marking(Api(), [["green"], []]) == ("TLP:GREEN, INTERNAL", [])
    assert reports._marking(Api(), [["green", "mitre"]]) == ("TLP:GREEN", ["Copyright MITRE"])
    assert reports._marking(Api(), [["green", "cap"]]) == ("TLP:GREEN", ["Capital S"])
    monkeypatch.setenv("REPORT_MARKING", "")
    assert reports._marking(Api(), [[]]) == ("TLP:AMBER", [])


def test_a_marking_we_cannot_read_stops_the_report():
    with pytest.raises(RuntimeError, match="hidden"):
        reports._marking(Api(), [["hidden"]])


class MarkedAssetApi(Api):
    """250 reports over two pages; only the last one is TLP:RED."""

    def query(self, q, v):
        if "Watchlist" in q:
            node = {"entity_type": "Domain-Name", "representative": {"main": "example.com"},
                    "objectLabel": [], "objectMarking": marked("green")}  # fmt: skip
            info = {"hasNextPage": False}
            return {"data": {"stixCoreObjects": {"edges": [{"node": node}], "pageInfo": info}}}
        cve = {"entity_type": "Vulnerability", "name": "CVE-9", "objectMarking": marked("pap-red", "clear")}  # fmt: skip  # noqa: E501
        all_ = [{"name": f"Leak {i} example.com", "published": "2026-11-12", "description": "",
                 "objectMarking": marked("red" if i == 249 else "clear", "mitre"),
                 "objects": {"edges": [{"node": cve}]}} for i in range(250)]  # fmt: skip
        start = int(v["after"] or 0)
        info = {"hasNextPage": start == 0, "endCursor": "200"}
        edges = [{"node": n} for n in all_[start : start + 200]]
        return {"data": {"reports": {"pageInfo": info, "edges": edges}}}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_asset_pdf_lists_every_report_and_marks_every_page(tmp_path, lang):
    text = pages(reports.asset(MarkedAssetApi(), "example.com", lang, 30), tmp_path)
    assert len(text) > 1 and all("TLP:RED" in p and "PAP:RED" in p for p in text)
    assert "Leak 249 example.com" in "".join(text) and "Copyright MITRE" in text[-1]


def test_detail_pdf_takes_notes_and_threats_into_the_marking_and_says_what_it_left_out(tmp_path):
    class OneCve(Api):
        note, rel, threat = "clear", "clear", "clear"

        def query(self, q, v):
            rel = {"objectMarking": marked(self.rel),
                   "from": {"name": "APT-X", "objectMarking": marked(self.threat)}}  # fmt: skip
            node = {
                "name": "CVE-2026-1", "created": None, "objectMarking": marked("clear"),
                "notes": {"edges": [{"node": {"attribute_abstract": reports.CISA_NOTE,
                          "content": KEV_NOTE, "objectMarking": marked(self.note)}}]},
                "externalReferences": {"pageInfo": {"globalCount": 9}, "edges": [
                    {"node": {"url": f"https://nvd.example/{i}"}} for i in range(5)]},
                "stixCoreRelationships": {"pageInfo": {"globalCount": 72},
                                          "edges": [{"node": rel}]},
            }  # fmt: skip
            edges = [{"node": node}]
            return {"data": {"vulnerabilities": {"pageInfo": {"globalCount": 1}, "edges": edges}}}

    def text(api):
        return "".join(pages(reports.vulnerabilities(api, "en", 10, detail=True), tmp_path))

    plain = text(OneCve())
    assert "TLP:CLEAR" in plain and "TLP:AMBER" not in plain
    assert "Advisory links: 5 of 9 shown" in plain and "APT-X (1 of 72 shown)" in plain
    for part in ("note", "rel", "threat"):
        api = OneCve()
        setattr(api, part, "red")
        assert "TLP:RED" in text(api), part


def test_vulnerability_pdf_shows_the_marking_of_the_listed_cves(tmp_path):
    class Red(VulnApi):
        def query(self, q, v):
            out = super().query(q, v)
            out["data"]["vulnerabilities"]["edges"][0]["node"]["objectMarking"] = marked("red")
            return out

    assert "TLP:RED" in pages(reports.vulnerabilities(Red(), "en", 25), tmp_path)[0]


@pytest.mark.parametrize("part", ["term", "report", "cve", "country"])
def test_each_object_an_asset_report_shows_counts_for_the_marking(tmp_path, part):
    def ids(name):
        return marked("red" if name == part else "clear")

    class One(Api):
        def query(self, q, v):
            info = {"hasNextPage": False}
            if "Watchlist" in q:
                node = {"entity_type": "Domain-Name", "representative": {"main": "example.com"},
                        "objectLabel": [], "objectMarking": ids("term")}  # fmt: skip
                return {"data": {"stixCoreObjects": {"edges": [{"node": node}], "pageInfo": info}}}
            objects = [
                {"entity_type": "Vulnerability", "name": "CVE-9", "objectMarking": ids("cve")},
                {"entity_type": "Country", "name": "Syria", "objectMarking": ids("country")},
            ]
            node = {"name": "example.com", "published": "2026-11-12", "description": "",
                    "objectMarking": ids("report"),
                    "objects": {"edges": [{"node": o} for o in objects]}}  # fmt: skip
            return {"data": {"reports": {"pageInfo": info, "edges": [{"node": node}]}}}

    assert "TLP:RED" in pages(reports.asset(One(), "example.com", "en", 30), tmp_path)[0]


def selection(query, *path):
    """The GraphQL fields selected at a path, so a test sees what is really asked for."""
    nodes = [parse(query).definitions[0]]
    for name in path:
        nodes = [
            s for n in nodes for s in n.selection_set.selections
            if (s.name.value if hasattr(s, "name") else s.type_condition.name.value) == name
        ]  # fmt: skip
        assert nodes, name
    return nodes[0]


def test_the_queries_ask_for_every_marking_and_every_page():
    def asks(query, *path):
        fields = selection(query, *path).selection_set.selections
        return "objectMarking" in {f.name.value for f in fields if hasattr(f, "name")}

    vuln = ("vulnerabilities", "edges", "node")
    rel = (*vuln, "stixCoreRelationships", "edges", "node")
    assert asks(reports._VULNS, *vuln) and asks(reports._DETAIL, *vuln)
    assert asks(reports._DETAIL, *vuln, "notes", "edges", "node")
    assert asks(reports._DETAIL, *rel) and asks(reports._DETAIL, *rel, "from", "StixCoreObject")
    node = ("reports", "edges", "node")
    linked = (*node, "objects", "edges", "node")
    assert asks(reports._REPORTS, *node)
    assert asks(reports._REPORTS, *linked, "Vulnerability")
    assert asks(reports._REPORTS, *linked, "Country")
    args = {a.name.value: a.value for a in selection(reports._REPORTS, "reports").arguments}
    assert args["after"].name.value == "after"
    args = {a.name.value: a.value for a in selection(reports._REPORTS, *node, "objects").arguments}
    assert args["all"].value is True and "first" not in args
