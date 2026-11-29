import base64
import json
from datetime import UTC, datetime

from hex_common import inventory

MANIFEST = base64.b64encode(json.dumps({"widgets": {"a": {}, "b": {}}}).encode()).decode()


def edges(*nodes):
    return {"edges": [{"node": n} for n in nodes]}


class Api:
    """Answers the inventory query and the counts; counts come from `totals` by filter value."""

    def __init__(self, labels=("hex-watch", "leakradar"), totals=None, version="7.1"):
        self.labels, self.totals, self.version = labels, totals or {}, version

    def query(self, q, v):
        if "HexInventoryLabels" in q:  # two pages, to prove paging
            labels = [{"id": "id-" + x, "value": x} for x in self.labels]
            first = v["after"] is None
            part = labels[:1] if first else labels[1:]
            info = {"endCursor": "c1", "hasNextPage": first and len(labels) > 1}
            return {"data": {"labels": {**edges(*part), "pageInfo": info}}}
        if "HexInventoryUsers" in q:
            user = {"user_email": "a@x", "groups": edges({"name": "Default"})}
            return {"data": {"users": {**edges(user), "pageInfo": {"hasNextPage": False}}}}
        if "HexInventoryCount" in q:
            value = v["filters"]["filters"][0]["values"][0]
            return {"data": {"stixCoreObjectsNumber": {"total": self.totals.get(value, 0)}}}
        return {"data": {
            "about": {"version": self.version},
            "workspaces": edges({"name": "Threat overview", "type": "dashboard",
                                 "manifest": MANIFEST}),
            "groups": edges({"name": "Default", "default_dashboard": {"name": "Threat overview"}},
                            {"name": "Connectors", "default_dashboard": None}),
            "roles": edges({"name": "Connector"}),
            "connectors": [{"name": "LeakRadar dark web", "connector_type": "INTERNAL_ENRICHMENT"}],
            "streamCollections": edges({"name": "hex703 alerting"}),
            "retentionRules": edges({"name": "hex703 temp"}),
            "triggersKnowledge": edges({"name": "hex703 alerts"}),
        }}  # fmt: skip


NOW = datetime(2026, 11, 29, tzinfo=UTC)


def test_take_lists_our_setup_and_counts():
    inv = inventory.take(Api(totals={"Report": 831, "id-leakradar": 199}), NOW)
    assert inv["version"] == "7.1" and inv["taken"] == "2026-11-29T00:00:00Z"
    (dash,) = inv["lists"]["dashboards"]
    assert dash.startswith("dashboard: Threat overview (2 widgets, ")
    assert inv["lists"]["groups"] == ["Connectors", "Default (home: Threat overview)"]
    assert inv["lists"]["users"] == ["a@x: Default"]
    assert inv["lists"]["connectors"] == ["LeakRadar dark web (INTERNAL_ENRICHMENT)"]
    assert inv["counts"]["Report"] == 831 and inv["counts"]["label leakradar"] == 199
    assert "label dark-web" not in inv["counts"]  # a label that does not exist is not counted
    json.dumps(inv)  # saved as JSON


def test_compare_flags_what_was_lost_and_reports_what_came():
    before = inventory.take(Api(totals={"Report": 10, "Note": 5}), NOW)
    after = inventory.take(Api(labels=("leakradar", "new-feed-label"),
                               totals={"Report": 12, "Note": 4}, version="7.2"), NOW)  # fmt: skip
    rows = {(r["section"], r["status"], r["detail"]) for r in inventory.compare(before, after)}
    assert ("version", "changed", "7.1 -> 7.2") in rows
    assert ("labels", "removed", "hex-watch") in rows and (
        "labels",
        "added",
        "new-feed-label",
    ) in rows
    assert ("Report", "grew", "10 -> 12") in rows and ("Note", "shrank", "5 -> 4") in rows
    assert ("roles", "same", "1 items") in rows
    lost = {
        r["detail"] for r in inventory.compare(before, after) if r["status"] in inventory.PROBLEMS
    }
    assert lost == {"hex-watch", "5 -> 4"}


def test_identical_inventories_have_no_problem():
    inv = inventory.take(Api(totals={"Report": 3}), NOW)
    assert all(r["status"] == "same" for r in inventory.compare(inv, inv))


def test_a_changed_dashboard_shows_as_removed_and_added():
    before = inventory.take(Api(), NOW)
    after = json.loads(json.dumps(before))
    after["lists"]["dashboards"] = [
        before["lists"]["dashboards"][0].replace("2 widgets", "3 widgets")
    ]
    statuses = [
        r["status"] for r in inventory.compare(before, after) if r["section"] == "dashboards"
    ]
    assert sorted(statuses) == ["added", "removed"]


def test_main_needs_save_or_compare_and_a_file(capsys):
    assert inventory.main([]) == 2 and inventory.main(["bogus", "x"]) == 2
    assert "usage" in capsys.readouterr().out


def test_labels_are_read_page_by_page_and_a_full_page_fails_loudly():
    inv = inventory.take(Api(labels=("a", "b", "c")), NOW)
    assert inv["lists"]["labels"] == ["a", "b", "c"]

    class Full(Api):
        def query(self, q, v):
            answer = super().query(q, v)
            if "HexInventory {" in q or q.startswith("query HexInventory {"):
                answer["data"]["roles"]["pageInfo"] = {"hasNextPage": True}
            return answer

    import pytest

    with pytest.raises(RuntimeError, match="too many roles"):
        inventory.take(Full(), NOW)


def test_compare_exit_codes_lost_one_none_zero_broken_two(tmp_path, monkeypatch, capsys):
    import pycti

    from hex_common import settings

    monkeypatch.setattr(pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(settings, "secret", lambda name: "token")
    saved = inventory.take(Api(totals={"Report": 5}), NOW)
    f = tmp_path / "before.json"
    f.write_text(json.dumps(saved))
    monkeypatch.setattr(inventory, "take", lambda api: saved)
    assert inventory.main(["compare", str(f)]) == 0
    shrunk = json.loads(json.dumps(saved))
    shrunk["counts"]["Report"] = 4
    monkeypatch.setattr(inventory, "take", lambda api: shrunk)
    assert inventory.main(["compare", str(f)]) == 1

    def broken(api):
        raise RuntimeError("OpenCTI down")

    monkeypatch.setattr(inventory, "take", broken)
    assert inventory.main(["compare", str(f)]) == 2
    assert "OpenCTI down" in capsys.readouterr().err
