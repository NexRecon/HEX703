from connector_report_links import __main__ as app
from connector_report_links import reports


class Api:
    def __init__(self, nodes):
        self.nodes, self.calls = nodes, []

    def query(self, q, v):
        self.calls.append(v)
        page = {"edges": [{"node": n} for n in self.nodes], "pageInfo": {"hasNextPage": False}}
        return {"data": {"reports": page}}


NODES = [
    {"id": "r1", "name": "KEV adds CVE-2026-0001", "description": None, "created_at": "2026-11-01T00:00:00Z"},  # noqa: E501
    {"id": "r2", "name": "Hiring news", "description": "nothing here", "created_at": "2026-11-02T00:00:00Z"},  # noqa: E501
]  # fmt: skip


def test_asks_for_reports_without_objects_created_after_the_point():
    api = Api([])
    list(reports.newer_than(api, "2026-11-01T00:00:00Z"))
    got = {f["key"][0]: (f["operator"], f["values"]) for f in api.calls[0]["filters"]["filters"]}
    assert got == {"objects": ("nil", []), "created_at": ("gt", ["2026-11-01T00:00:00Z"])}


def test_links_only_reports_that_name_something_and_moves_the_point_on():
    linked = []
    since, counts = app.scan(
        Api(NODES), "2026-10-01T00:00:00Z", [], lambda r, n, i: linked.append((r, i))
    )  # noqa: E501
    assert [r for r, _ in linked] == ["r1"]
    assert since == "2026-11-02T00:00:00Z"  # past the report with nothing too: looked at once
    assert counts == {"reports": 2, "linked": 1, "objects": 1}


def test_state_point_round_trip_and_first_run_window(tmp_path):
    p = tmp_path / "s.json"
    assert app.load_since(p, 30) < "2026-12-31"
    app.save_since(p, "2026-11-02T00:00:00Z")
    assert app.load_since(p, 30) == "2026-11-02T00:00:00Z"
