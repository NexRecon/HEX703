import copy
import json
from datetime import UTC, datetime, timedelta

import pycti
import pytest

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


SINCE = "2026-10-01T00:00:00Z"
CVE1, CVE3 = (pycti.Vulnerability.generate_id(f"CVE-2026-000{n}") for n in (1, 3))


def ok(rid, new, ids):
    return []


def entry(created_at, left=(), days=0):
    first = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    return {"created_at": created_at, "first": first, "left": list(left)}


class Saved(list):
    def __call__(self, since, retry):
        self.append((since, copy.deepcopy(retry)))


def test_links_reports_that_name_something_and_saves_the_point_after_each():
    linked, saved, retry = [], Saved(), {}

    def link(rid, new, ids):
        linked.append(rid)
        assert list(saved[-1][1]) == [rid]  # kept before linking: a stop here loses nothing
        return []

    since, counts = app.scan(Api(NODES), SINCE, retry, [], link, saved)
    assert linked == ["r1", "r3"] and retry == {}
    done = [s for s, kept in saved if not kept]
    assert done == ["2026-11-01T00:00:00Z", "2026-11-02T00:00:00Z", "2026-11-03T00:00:00Z"]
    assert since == "2026-11-03T00:00:00Z"
    assert counts == {"reports": 3, "linked": 2, "objects": 2, "failed": 0}


def test_a_report_that_fails_is_kept_for_the_next_pass_and_the_others_go_on(caplog):
    def link(rid, new, ids):
        if rid == "r1":
            raise ValueError("rejected by OpenCTI")
        return []

    saved, retry = Saved(), {}
    since, counts = app.scan(Api(NODES), SINCE, retry, [], link, saved)
    assert counts == {"reports": 3, "linked": 1, "objects": 1, "failed": 1}
    assert since == "2026-11-03T00:00:00Z" and list(retry) == ["r1"] and saved[-1] == (since, retry)
    assert "tried again next pass" in caplog.text

    linked = []
    app.scan(Api(NODES), since, retry, [], lambda rid, new, ids: linked.append(ids) or [])
    assert [CVE1] in linked and retry == {}  # linked on the next pass


def test_only_the_links_that_failed_are_tried_again():
    text = {**NODES[0], "description": "and CVE-2026-0003, CVE-2026-0005"}
    retry, asked = {}, []

    def link(rid, new, ids):
        asked.append((sorted(o.type for o in new), ids))
        return [CVE3] if len(asked) == 1 else []

    since, counts = app.scan(Api([text]), SINCE, retry, [], link)
    assert counts == {"reports": 1, "linked": 1, "objects": 2, "failed": 1}
    assert retry["r1"]["left"] == [CVE3]
    api = Api([text])
    app.scan(api, since, retry, [], link)
    assert asked[1] == (["identity", "vulnerability"], [CVE3]) and retry == {}
    keys = [[f["key"][0] for f in c["filters"]["filters"]] for c in api.calls]
    assert keys == [["objects", "externalReferences", "objectLabel", "created_at"],
                    ["externalReferences", "objectLabel", "created_at"]]  # fmt: skip


def test_given_up_after_seven_days_and_a_deleted_report_is_dropped(caplog):
    def link(rid, new, ids):
        raise ValueError("rejected")

    class Old(Api):
        """r1 and r3 already have some links: only a read without that filter finds them."""

        def query(self, q, v):
            page = super().query(q, v)
            if v["filters"]["filters"][0]["key"] == ["objects"]:
                page["data"]["reports"]["edges"] = []
            return page

    retry = {"r1": entry(NODES[0]["created_at"], days=8), "gone": entry(NODES[1]["created_at"]),
             "r3": entry(NODES[2]["created_at"], days=6)}  # fmt: skip
    saved = Saved()
    app.scan(Old(NODES), "2026-11-03T00:00:00Z", retry, [], link, saved)
    assert list(retry) == ["r3"] and list(saved[-1][1]) == ["r3"]
    assert "given up after 7 days" in caplog.text


def test_one_stops_after_the_reports_time():
    class Pages(Api):
        def query(self, q, v):
            page = super().query(q, v)
            page["data"]["reports"]["pageInfo"] = {"hasNextPage": True, "endCursor": "c"}
            return page

    api = Pages(NODES)
    assert reports.one(api, "r1", NODES[0]["created_at"])["id"] == "r1"
    assert reports.one(api, "gone", NODES[0]["created_at"]) is None and len(api.calls) == 2


def test_state_round_trip_first_run_window_and_a_state_file_from_before(tmp_path):
    p = tmp_path / "s.json"
    since, retry = app.load_state(p, 30)
    assert since < "2026-12-31" and retry == {}
    p.write_text(json.dumps({"since": "2026-11-01T00:00:00Z"}))  # written before #200
    assert app.load_state(p, 30) == ("2026-11-01T00:00:00Z", {})
    kept = {"r1": entry("2026-11-01T00:00:00Z", ["vulnerability--x"])}
    app.save_state(p, "2026-11-02T00:00:00Z", kept)
    assert app.load_state(p, 30) == ("2026-11-02T00:00:00Z", kept)


def test_an_extraction_error_is_one_failed_report_not_a_stuck_pass(monkeypatch):
    def boom(text, known):
        if "Hiring" in text:
            raise ValueError("bad input")
        return [], ["vulnerability--x"]

    monkeypatch.setattr(app.links, "objects", boom)
    retry = {}
    since, counts = app.scan(Api(NODES), SINCE, retry, [], ok)
    assert counts["failed"] == 1 and counts["linked"] == 2 and since == "2026-11-03T00:00:00Z"
    assert list(retry) == ["r2"]


def test_opencti_unreachable_stops_the_pass_and_the_next_one_tries_the_report_again():
    saved, retry = Saved(), {}

    def down(rid, new, ids):
        raise ConnectionError("OpenCTI down")  # requests' ConnectionError is an OSError too

    with pytest.raises(OSError):
        app.scan(Api(NODES), SINCE, retry, [], down, saved)
    since, retry = saved[-1]
    assert since == NODES[0]["created_at"] and list(retry) == ["r1"]

    # r1 cuts every try off (e.g. a timeout): the others are linked first, r1 is kept, and it
    # goes behind the other waiting reports
    retry["r3"] = entry(NODES[2]["created_at"])
    linked = []

    def slow(rid, new, ids):
        if rid == "r1":
            raise TimeoutError
        linked.append(rid)
        return []

    more = {**NODES[0], "id": "r4", "created_at": "2026-11-04T00:00:00Z"}
    with pytest.raises(OSError):
        app.scan(Api([*NODES, more]), since, retry, [], slow, saved)
    since, retry = saved[-1]
    assert linked == ["r4"] and list(retry) == ["r3", "r1"] and since == "2026-11-04T00:00:00Z"


class OpenCTI:
    def __init__(self, refuses):
        self.report, self.refuses, self.added = self, refuses, []

    def add_stix_object_or_stix_relationship(self, id, stixObjectOrStixRelationshipId):
        if stixObjectOrStixRelationshipId in self.refuses:
            raise self.refuses[stixObjectOrStixRelationshipId]
        self.added.append((id, stixObjectOrStixRelationshipId))


def test_a_rejected_value_does_not_cost_the_report_its_other_links(monkeypatch, caplog):
    imported = []
    monkeypatch.setattr(
        app.stix_import, "import_bundle", lambda api, b, update: imported.append(update)
    )
    new, ids = app.links.objects("CVE-2026-0001 CVE-2026-0003", [])
    api = OpenCTI({CVE1: ValueError("ELEMENT_NOT_FOUND")})
    assert app.link(api, "r1", new, ids) == [CVE1]
    assert api.added == [("r1", CVE3)] and imported == [False]
    assert CVE1 in caplog.text
    with pytest.raises(OSError):  # OpenCTI unreachable is not a rejected value
        app.link(OpenCTI({CVE1: ConnectionError()}), "r1", [], ids)


def test_main_keeps_the_retry_list_between_passes(tmp_path, monkeypatch):
    state, token = tmp_path / "s.json", tmp_path / "token"
    token.write_text("t")
    monkeypatch.setenv("OPENCTI_TOKEN_FILE", str(token))
    monkeypatch.setenv("REPORT_LINKS_STATE_FILE", str(state))
    app.save_state(state, "2026-11-01T00:00:00Z", {})
    api = Api(NODES[:1])
    api.report = OpenCTI({CVE1: ValueError("rejected")})
    monkeypatch.setattr(app.pycti, "OpenCTIApiClient", lambda *a, **k: api)
    monkeypatch.setattr(app.countries, "read", lambda api: [])
    monkeypatch.setattr(app.stix_import, "import_bundle", lambda *a, **k: [])

    class Stop(Exception):
        pass

    def sleep(_):
        raise Stop

    monkeypatch.setattr(app.time, "sleep", sleep)
    with pytest.raises(Stop):
        app.main()
    assert app.load_state(state, 1)[1]["r1"]["left"] == [CVE1]
    api.report = OpenCTI({})
    with pytest.raises(Stop):
        app.main()
    assert api.report.added == [("r1", CVE1)] and app.load_state(state, 1)[1] == {}
