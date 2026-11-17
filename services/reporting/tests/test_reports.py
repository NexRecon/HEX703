from service_reporting import reports
from service_reporting.layout import Report


class Spy:
    def __init__(self, monkeypatch):
        self.rows, self.tables = [], []
        monkeypatch.setattr(
            Report, "row", lambda s, label, value, label_w=50: self.rows.append((label, value))
        )  # noqa: E501
        monkeypatch.setattr(
            Report, "table", lambda s, heads, rows, widths: self.tables.append(rows)
        )  # noqa: E501


class VulnApi:
    def __init__(self):
        self.calls = []

    def query(self, q, v):
        self.calls.append(v)
        n = len(self.calls)
        edges = [{"node": {"name": f"CVE-2026-000{n}", "created": "2026-11-10T00:00:00Z",
                           "x_opencti_cvss_base_score": 9.8, "x_opencti_epss_score": 0.5}}]  # fmt: skip  # noqa: E501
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


class AssetApi:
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
                }
            }  # noqa: E731

        reps = [
            {"name": "Leak at vpn.example.com", "published": "2026-11-12T00:00:00Z", "description": None,  # noqa: E501
             "objects": {"edges": [cve("CVE-1", 5.0, False), cve("CVE-2", 9.8, True),
                                   {"node": {"entity_type": "Country", "name": "Syria"}}]}},
            {"name": "Examples of commerce", "published": "2026-11-11T00:00:00Z", "description": "fuzzy hit only",  # noqa: E501
             "objects": {"edges": [cve("CVE-3", 10.0, False)]}},
            {"name": "Again example.com", "published": "2026-11-10T00:00:00Z", "description": "",
             "objects": {"edges": [cve("CVE-2", 9.8, True), {"node": {}}]}},
        ]  # fmt: skip
        return {"data": {"reports": {"edges": [{"node": r} for r in reps]}}}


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
            return {"data": {"reports": {"edges": []}}}

    reports.asset(Empty(), "acme", "en", 30)
    assert dict(spy.rows)["Term"] == "keyword: acme" and dict(spy.rows)["On the watchlist"] == "no"
