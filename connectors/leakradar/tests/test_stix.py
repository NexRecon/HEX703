import json

import pytest

from connector_leakradar import stix
from connector_leakradar.__main__ import pull

PASSWORD = "Summer2026!"
RUN = {"id": 7, "sent_at": "2026-11-01T10:00:00Z", "dataset": "stealer_logs"}
RAW_RUN = {"id": 8, "sent_at": "2026-11-01T10:00:00Z", "dataset": "raw_files", "notification_id": 3}
CRED = {
    "id": "lr-1",
    "url": "https://vpn.corp.example/login",
    "username": "jdoe@corp.example",
    "is_email": True,
    "password": PASSWORD,
    "unlocked": True,
    "category": "employees",
    "added_at": "2026-10-30T09:00:00Z",
}
RAW = {
    "id": "215:x.bin/RU_1_22.09.2026/All Passwords.txt:4",
    "item_type": "raw",
    "container_id": 215,
    "entry_path": "x.bin/RU_1_22.09.2026/All Passwords.txt",
    "seq": 4,
    "ingested_at": "2026-10-31T04:00:00Z",
}


def by_type(objects):
    return {o.type: o for o in objects}


def test_credential_maps_url_host_account_and_report():
    objs = by_type(stix.item_objects(CRED, RUN, None))
    assert objs["url"].value == CRED["url"]
    assert objs["domain-name"].value == "vpn.corp.example"
    assert objs["email-addr"].value == "jdoe@corp.example"
    report = objs["report"]
    assert set(report.object_refs) == {objs[t].id for t in ("url", "domain-name", "email-addr")}
    assert report.created_by_ref == stix.AUTHOR.id
    assert {"leakradar", "unlocked", "category:employees"} <= set(report.labels)
    assert report.confidence == 85


def test_credential_with_ip_host_and_plain_username():
    item = dict(CRED, url="http://198.51.100.7/", username="jdoe", is_email=False, unlocked=False)
    objs = by_type(stix.item_objects(item, RUN, None))
    assert objs["ipv4-addr"].value == "198.51.100.7"
    assert objs["user-account"].account_login == "jdoe"
    assert "locked" in objs["report"].labels and objs["report"].confidence == 70


def test_password_never_reaches_the_bundle():
    text = stix.bundle(stix.item_objects(CRED, RUN, None)).serialize()
    assert PASSWORD not in text and '"password' not in text.lower()


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        ("corp.example", "domain-name"),
        ("it@corp.example", "email-addr"),
        ("198.51.100.7", "ipv4-addr"),
        ("2001:db8::1", "ipv6-addr"),
    ],
)
def test_raw_file_hit_uses_the_monitored_value(value, kind):
    objs = by_type(stix.item_objects(RAW, RAW_RUN, value))
    assert objs[kind].value == value
    assert objs["file"].name == "All Passwords.txt"
    assert "block 4" in objs["report"].name and "locked" in objs["report"].labels


def test_raw_file_hit_without_monitored_value_is_an_error():
    with pytest.raises(stix.ShapeError):
        stix.item_objects(RAW, RAW_RUN, None)


def test_credential_without_url_or_username_is_an_error():
    with pytest.raises(stix.ShapeError):
        stix.item_objects({"id": "lr-2"}, RUN, None)


def mapped_ids():
    objects = stix.item_objects(CRED, RUN, None) + stix.item_objects(RAW, RAW_RUN, "corp.example")
    return [o.id for o in objects]


def test_ids_are_stable_across_runs():
    assert mapped_ids() == mapped_ids()


def test_bundle_lists_each_object_once():
    objects = stix.item_objects(CRED, RUN, None) + stix.item_objects(
        dict(CRED, id="lr-3"), RUN, None
    )
    ids = [o["id"] for o in json.loads(stix.bundle(objects).serialize())["objects"]]
    assert len(ids) == len(set(ids))


class FakeClient:
    def notifications(self):
        return [{"id": 3, "type": "raw", "value": None, "filters": {"q": "corp.example"}}]

    def notification_runs(self, page_size):
        return [RUN, RAW_RUN]

    def run_items(self, run_id):
        return [CRED] if run_id == 7 else [RAW]


def test_pull_sends_one_bundle_per_run_and_a_second_pull_sends_the_same_ids():
    sent = []
    assert pull(FakeClient(), runs=20, send=sent.append) == 0
    assert pull(FakeClient(), runs=20, send=sent.append) == 0
    ids = [sorted(o["id"] for o in json.loads(b)["objects"]) for b in sent]
    assert len(ids) == 4 and ids[:2] == ids[2:]
    assert "corp.example found in leaked file" in sent[1]  # value resolved from filters.q
    assert PASSWORD not in "".join(sent)


def test_pull_dry_run_sends_nothing(caplog):
    with caplog.at_level("INFO"):
        assert pull(FakeClient(), runs=20) == 0
    assert caplog.text.count("dry run, nothing sent") == 2
