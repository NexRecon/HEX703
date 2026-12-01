import json
from datetime import UTC, datetime

import pytest

from connector_leakradar.darkweb import handle, value_of

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
POST = {"id": "p1", "title": "Selling corp.example access", "author": "seller01",
        "source_name": "Forum A", "content": "jdoe@corp.example:Summer2026! fresh"}  # fmt: skip


class Client:
    def __init__(self, found):
        self.found, self.asked = found, []

    def dark_web_search(self, query, page_size):
        self.asked.append((query, page_size))
        return self.found


def entity(**kw):
    return {"standard_id": "domain-name--0b5a6a43-6b1a-5d3c-9b0f-1d2c3e4f5a6b",
            "observable_value": "corp.example", "objectMarking": [], **kw}  # fmt: skip


def run(ent, found=None):
    client, sent = Client(found or {"items": [POST], "total": 7}), []
    status = handle({"enrichment_entity": ent}, client, sent.append, "http://r/post", 25, NOW)
    return status, client.asked, sent


@pytest.mark.parametrize(
    "ent, value",
    [({"observable_value": " corp.example "}, "corp.example"),
     ({"observable_value": "ceo@corp.example"}, "ceo@corp.example"),
     ({"name": "Corp Example"}, "Corp Example")],
)  # fmt: skip
def test_value_per_entity_type(ent, value):
    assert value_of(ent) == value


def test_a_click_saves_each_post_as_its_own_report_as_found_on_the_entity():
    status, asked, sent = run(entity())
    assert asked == [("corp.example", 25)] and status.startswith("1 of 7 dark web posts saved")
    (report,) = [o for o in json.loads(sent[0])["objects"] if o["type"] == "report"]
    assert report["object_refs"] == [entity()["standard_id"]]
    assert report["name"] == "Dark web: Selling corp.example access"
    assert any(r.get("url") == "http://r/post?id=p1" for r in report["external_references"])
    assert "jdoe@corp.example:Summer2026" in sent[0]  # stored as found (#203)


def test_a_truncated_post_is_read_in_full_first():
    client, sent = (
        Client({"items": [{**POST, "truncated": True, "content": "cut"}], "total": 1}),
        [],
    )
    client.dark_web_post = lambda pid: {**POST, "content": "the whole post " * 3}
    handle({"enrichment_entity": entity()}, client, sent.append, "", 25, NOW)
    (report,) = [o for o in json.loads(sent[0])["objects"] if o["type"] == "report"]
    assert report["description"].count("the whole post") == 3 and "cut" not in report["description"]


@pytest.mark.parametrize("marking", ["TLP:RED", "TLP:AMBER+STRICT", "PAP:RED"])
def test_a_value_not_to_be_shared_is_never_sent_to_leakradar(marking):
    status, asked, sent = run(entity(objectMarking=[{"definition": marking}]))
    assert asked == [] and sent == [] and status == f"{marking}: not sent to LeakRadar"


def test_amber_is_searched():
    assert run(entity(objectMarking=[{"definition": "TLP:AMBER"}]))[1] == [("corp.example", 25)]


def test_no_posts_no_report():
    status, _, sent = run(entity(), {"items": [], "total": 0})
    assert sent == [] and status == "No dark web posts mention corp.example"


def test_nothing_to_search_for_calls_nothing():
    status, asked, _ = run(entity(observable_value="", name=None))
    assert asked == [] and status == "Nothing to search for"


def test_a_post_that_cannot_be_read_in_full_is_saved_as_found_and_the_rest_still_are():
    from connector_leakradar.client import LeakRadarError

    cut = {**POST, "id": "p2", "truncated": True, "content": "the preview"}
    client, sent = Client({"items": [cut, POST], "total": 2}), []

    def fail(pid):
        raise LeakRadarError("LeakRadar GET /search/dark-web/post/p2 failed after 3 tries")

    client.dark_web_post = fail
    status = handle({"enrichment_entity": entity()}, client, sent.append, "", 25, NOW)
    reports = [o for o in json.loads(sent[0])["objects"] if o["type"] == "report"]
    assert len(reports) == 2 and any("the preview" in r["description"] for r in reports)
    assert status.endswith("; 1 saved as preview only (could not read in full)")
