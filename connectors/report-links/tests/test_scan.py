import copy
import json
from datetime import UTC, datetime, timedelta

import pycti
import pytest

from connector_report_links import __main__ as app
from connector_report_links import reports


class Api:
    """Every read as new returns `nodes`, a read by id those of them asked for."""

    def __init__(self, nodes, new=True):
        self.nodes, self.new, self.calls = nodes, new, []

    def query(self, q, v):
        self.calls.append(v)
        asked = [f["values"] for f in v["filters"]["filters"] if f["key"] == ["ids"]]
        found = [n for n in self.nodes if n["id"] in asked[0]] if asked else self.nodes
        edges = [{"node": n} for n in (found if asked or self.new else [])]
        return {"data": {"reports": {"edges": edges, "pageInfo": {"hasNextPage": False}}}}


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


def ok(rid, new, left):
    left.clear()


def entry(created_at, left=None, days=0, tries=3):
    first = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    return {"created_at": created_at, "first": first, "tries": tries, "left": left}


def rejected(rid, new, left):
    raise ValueError("rejected")


def waits(retry):
    return [i for i, e in retry.items() if not e.get("given_up")]


class Saved(list):
    def __call__(self, since, retry):
        self.append((since, copy.deepcopy(retry)))


def test_links_reports_that_name_something_and_saves_the_point_after_each():
    linked, saved, retry = [], Saved(), {}

    def link(rid, new, left):
        linked.append(rid)
        assert saved[-1][1][rid]["left"] == left  # kept before linking: a stop loses nothing
        left.clear()

    since, counts = app.scan(Api(NODES), SINCE, retry, [], link, saved)
    assert linked == ["r1", "r3"] and retry == {}
    done = [s for s, kept in saved if not kept]
    assert done == ["2026-11-01T00:00:00Z", "2026-11-02T00:00:00Z", "2026-11-03T00:00:00Z"]
    assert since == "2026-11-03T00:00:00Z"
    assert counts == {"reports": 3, "linked": 2, "objects": 2, "failed": 0, "not found": 0}


def test_a_report_that_fails_is_kept_for_the_next_pass_and_the_others_go_on(caplog):
    def link(rid, new, left):
        if rid == "r1":
            raise ValueError("rejected by OpenCTI")
        left.clear()

    saved, retry = Saved(), {}
    since, counts = app.scan(Api(NODES), SINCE, retry, [], link, saved)
    assert counts == {"reports": 3, "linked": 1, "objects": 1, "failed": 1, "not found": 0}
    assert since == "2026-11-03T00:00:00Z" and list(retry) == ["r1"] and saved[-1] == (since, retry)
    assert "tried again later" in caplog.text

    linked = []
    app.scan(
        Api(NODES), since, retry, [], lambda rid, new, left: linked.extend(left) or left.clear()
    )
    assert CVE1 in linked and retry == {}  # linked on the next pass


def test_only_the_links_that_failed_are_tried_again():
    text = {**NODES[0], "description": "and CVE-2026-0003, CVE-2026-0005"}
    retry, asked = {}, []

    def link(rid, new, left):
        asked.append((sorted(o.type for o in new), list(left)))
        left[:] = [CVE3] if len(asked) == 1 else []

    since, counts = app.scan(Api([text]), SINCE, retry, [], link)
    assert counts == {"reports": 1, "linked": 1, "objects": 2, "failed": 1, "not found": 0}
    assert retry["r1"]["left"] == [CVE3]
    api = Api([text])
    app.scan(api, since, retry, [], link)
    assert asked[1] == (["identity", "vulnerability"], [CVE3]) and retry == {}
    keys = [[f["key"][0] for f in c["filters"]["filters"]] for c in api.calls]
    assert keys == [["objects", "externalReferences", "objectLabel", "created_at"],
                    ["ids", "externalReferences", "objectLabel"]]  # fmt: skip


R1, R2, R3 = (n["created_at"] for n in NODES)


def test_a_waiting_link_is_kept_when_the_country_is_not_read_this_time():
    retry, asked = {"r2": entry(R2, left=["location--x"])}, []
    app.scan(Api(NODES, new=False), R3, retry, [], lambda rid, new, left: asked.extend(left))
    assert asked == ["location--x"] and waits(retry) == ["r2"]


def test_a_report_with_no_link_added_does_not_count_as_linked():
    _, counts = app.scan(Api(NODES[:1]), SINCE, {}, [], lambda rid, new, left: None)
    assert counts["linked"] == 0 and counts["objects"] == 0 and counts["failed"] == 1


def test_given_up_after_seven_days_and_three_tries(caplog):
    retry = {"r1": entry(R1, days=8, tries=2), "r3": entry(R3, days=6)}
    api, saved = Api(NODES, new=False), Saved()
    _, counts = app.scan(api, R3, retry, [], rejected, saved)
    assert (
        waits(retry) == ["r3"] and saved[-1][1] == retry and "given up after 7 days" in caplog.text
    )
    assert counts["linked"] == 0 and counts["failed"] == 2
    long_stop = {"r1": entry(R1, days=30, tries=1)}  # the connector was off: more tries first
    app.scan(Api(NODES, new=False), R3, long_stop, [], rejected)
    assert waits(long_stop) == ["r1"]


def test_a_timeout_gives_up_like_any_other_failure(caplog):
    def down(rid, new, left):
        raise TimeoutError

    retry, saved = {"r1": entry(R1, days=8)}, Saved()
    with pytest.raises(OSError):
        app.scan(Api(NODES, new=False), R3, retry, [], down, saved)
    assert waits(saved[-1][1]) == [] and "given up after 7 days" in caplog.text


def test_a_report_given_up_at_the_point_is_not_read_as_new_again():
    retry, tried = {"r3": entry(R3, days=8)}, []

    def link(rid, new, left):
        tried.append(rid)
        raise ValueError

    app.scan(Api(NODES[2:]), R3, retry, [], link)
    app.scan(Api(NODES[2:]), R3, retry, [], link)
    assert tried == ["r3"]
    app.scan(Api([]), "2026-11-04T00:00:00Z", retry, [], link)
    assert retry == {}  # no read can return it any more


def test_a_report_not_found_waits_and_its_drop_is_logged_and_saved(caplog):
    retry = {"r1": entry(R1), "r3": entry(R3)}
    _, counts = app.scan(Api([]), R3, retry, [], ok)  # e.g. no read access for a moment
    assert counts["not found"] == 2 and counts["failed"] == 0 and caplog.text == ""
    assert waits(retry) == ["r1", "r3"] and "given up" not in caplog.text
    _, counts = app.scan(Api(NODES, new=False), R3, retry, [], ok)
    assert retry == {} and counts["linked"] == 2

    saved, retry = Saved(), {"gone": entry(R1, days=8)}
    _, counts = app.scan(Api([]), R3, retry, [], ok, saved)
    assert counts["not found"] == 1 and waits(saved[-1][1]) == []
    assert "report gone, given up after 7 days" in caplog.text

    retry = {"gone": entry(R1, days=1, tries=1)}
    app.scan(Api([]), R3, retry, [], ok, saved)
    assert saved[-1][1]["gone"]["tries"] == 2  # a miss is counted and saved


def test_waiting_reports_are_read_at_once_and_take_turns(monkeypatch):
    monkeypatch.setattr(app, "RETRY_BATCH", 2)
    nodes = [{**NODES[0], "id": f"w{i}"} for i in range(3)]
    api, retry = Api(nodes, new=False), {n["id"]: entry(R1) for n in nodes}
    app.scan(api, R3, retry, [], rejected)
    assert len(api.calls) == 2 and list(retry) == ["w2", "w0", "w1"]  # one read of new, one by id


def test_a_failed_read_of_waiting_reports_does_not_repeat_the_same_ones(monkeypatch):
    monkeypatch.setattr(app, "RETRY_BATCH", 1)
    saved = Saved()

    class Broken(Api):
        def query(self, q, v):
            if v["filters"]["filters"][0]["key"] == ["ids"]:
                raise ValueError("bad gateway")
            return super().query(q, v)

    with pytest.raises(ValueError):
        app.scan(Broken([]), R3, {"r1": entry(R1), "r3": entry(R3)}, [], ok, saved)
    assert list(saved[-1][1]) == ["r3", "r1"]


def test_a_cut_off_keeps_only_the_ids_not_added_yet():
    def link(rid, new, left):
        left.remove(CVE1)
        raise ConnectionError

    saved = Saved()
    with pytest.raises(OSError):
        app.scan(Api([{**NODES[0], "description": "CVE-2026-0003"}]), SINCE, {}, [], link, saved)
    assert saved[-1][1]["r1"]["left"] == [CVE3]


def test_state_round_trip_first_run_window_and_a_state_file_from_before(tmp_path, monkeypatch):
    p = tmp_path / "s.json"
    since, retry = app.load_state(p, 30)
    assert since < "2026-12-31" and retry == {}
    p.write_text(json.dumps({"since": "2026-11-01T00:00:00Z"}))  # written before #200
    assert app.load_state(p, 30) == ("2026-11-01T00:00:00Z", {})
    kept = {"r1": entry("2026-11-01T00:00:00Z", ["vulnerability--x"])}
    app.save_state(p, "2026-11-02T00:00:00Z", kept)
    assert app.load_state(p, 30) == ("2026-11-02T00:00:00Z", kept)

    def stopped(*a):
        raise RuntimeError

    monkeypatch.setattr(app.os, "replace", stopped)  # a stop while saving: the old file stays
    with pytest.raises(RuntimeError):
        app.save_state(p, "2026-11-03T00:00:00Z", {})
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

    def down(rid, new, left):
        raise ConnectionError("OpenCTI down")  # requests' ConnectionError is an OSError too

    with pytest.raises(OSError):
        app.scan(Api(NODES), SINCE, retry, [], down, saved)
    since, retry = saved[-1]
    assert since == NODES[0]["created_at"] and list(retry) == ["r1"]

    # r1 cuts every try off (e.g. a timeout): the others are linked first, r1 is kept, and it
    # goes behind the other waiting reports
    retry["r3"] = entry(NODES[2]["created_at"])
    linked = []

    def slow(rid, new, left):
        if rid == "r1":
            raise TimeoutError
        linked.append(rid)
        left.clear()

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
    left = list(ids)
    app.link(api, "r1", new, left)
    assert left == [CVE1]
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


@pytest.mark.parametrize("fails", [False, True])
def test_only_a_completed_pass_is_a_heartbeat(fails, tmp_path, monkeypatch):
    token = tmp_path / "token"
    token.write_text("t")
    monkeypatch.setenv("OPENCTI_TOKEN_FILE", str(token))
    monkeypatch.setenv("REPORT_LINKS_STATE_FILE", str(tmp_path / "s.json"))
    monkeypatch.setattr(app.pycti, "OpenCTIApiClient", lambda *a, **k: None)

    class Stop(Exception):
        pass

    def countries(_):
        if fails:
            raise ConnectionError
        return []

    def sleep(_):
        raise Stop

    done = []
    monkeypatch.setattr(app.countries, "read", countries)
    monkeypatch.setattr(app, "scan", lambda *a: ("2026-11-01T00:00:00Z", {"reports": 0}))
    monkeypatch.setattr(app.heartbeat, "beat", done.append)
    started = []
    monkeypatch.setattr(app.heartbeat, "start", started.append)
    monkeypatch.setattr(app.time, "sleep", sleep)
    with pytest.raises(Stop):
        app.main()
    assert done == ([] if fails else [900])
    assert started == [900]
