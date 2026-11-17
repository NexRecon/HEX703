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
    {"id": "r3", "name": "CVE-2026-0003 exploited", "description": "", "created_at": "2026-11-03T00:00:00Z"},  # noqa: E501
]  # fmt: skip


def test_asks_for_sourced_reports_without_objects_at_or_after_the_point():
    api = Api([])
    list(reports.newer_than(api, "2026-11-01T00:00:00Z"))
    got = {f["key"][0]: (f["operator"], f["values"]) for f in api.calls[0]["filters"]["filters"]}
    assert got == {
        "objects": ("nil", []),
        "externalReferences": ("not_nil", []),
        "objectLabel": ("not_eq", ["hex-no-links"]),
        "created_at": ("gte", ["2026-11-01T00:00:00Z"]),
    }


def test_links_reports_that_name_something_and_saves_the_point_after_each():
    linked, saved = [], []
    since, counts = app.scan(
        Api(NODES), "2026-10-01T00:00:00Z", [], lambda r, n, i: linked.append(r), saved.append
    )  # noqa: E501
    assert linked == ["r1", "r3"]
    assert saved == ["2026-11-01T00:00:00Z", "2026-11-02T00:00:00Z", "2026-11-03T00:00:00Z"]
    assert since == "2026-11-03T00:00:00Z"
    assert counts == {"reports": 3, "linked": 2, "objects": 2, "failed": 0}


def test_a_report_that_fails_is_logged_and_the_others_go_on():
    def link(rid, new, ids):
        if rid == "r1":
            raise ValueError("rejected by OpenCTI")

    since, counts = app.scan(Api(NODES), "2026-10-01T00:00:00Z", [], link)
    assert counts == {"reports": 3, "linked": 1, "objects": 1, "failed": 1}
    assert since == "2026-11-03T00:00:00Z"


def test_state_point_round_trip_and_first_run_window(tmp_path):
    p = tmp_path / "s.json"
    assert app.load_since(p, 30) < "2026-12-31"
    app.save_since(p, "2026-11-02T00:00:00Z")
    assert app.load_since(p, 30) == "2026-11-02T00:00:00Z"


def test_an_extraction_error_is_one_failed_report_not_a_stuck_pass(monkeypatch):
    def boom(text, known):
        if "Hiring" in text:
            raise ValueError("bad input")
        return [], ["vulnerability--x"]

    monkeypatch.setattr(app.links, "objects", boom)
    since, counts = app.scan(Api(NODES), "2026-10-01T00:00:00Z", [], lambda r, n, i: None)
    assert counts["failed"] == 1 and counts["linked"] == 2 and since == "2026-11-03T00:00:00Z"


def test_opencti_unreachable_stops_the_pass_without_passing_reports_over():
    import pytest

    saved = []

    def link(rid, new, ids):
        raise ConnectionError("OpenCTI down")  # requests' ConnectionError is an OSError too

    with pytest.raises(OSError):
        app.scan(Api(NODES), "2026-10-01T00:00:00Z", [], link, saved.append)
    assert saved == []  # the point did not move past r1
