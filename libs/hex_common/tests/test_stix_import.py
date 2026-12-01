import json
import logging

import pycti
import pytest

from hex_common.stix_import import import_bundle

ORG = {"type": "identity", "spec_version": "2.1", "name": "Corp", "identity_class": "organization",
       "id": pycti.Identity.generate_id("Corp", "organization")}  # fmt: skip
BAD = {**ORG, "id": pycti.Identity.generate_id("Bad", "organization"), "name": "Bad"}


def bundle(*objects):
    return json.dumps({"type": "bundle", "id": "bundle--0b5a6a43-6b1a-4d3c-9b0f-1d2c3e4f5a6b",
                       "objects": list(objects)})  # fmt: skip


@pytest.fixture
def api(monkeypatch):
    """The pinned pycti, no network: only the last step (the GraphQL call) is replaced."""
    client = pycti.OpenCTIApiClient("http://opencti.invalid", "token-not-real",
                                    log_level="error", perform_health_check=False)  # fmt: skip
    asked = []

    def import_object(item, *a, **k):
        asked.append(item["id"])
        if item["id"] == BAD["id"]:  # what OpenCTI answers for data it will not store
            raise ValueError("{'name': 'FUNCTIONAL_ERROR', 'message': 'not correctly formatted'}")
        return {"id": item["id"]}

    monkeypatch.setattr(client.stix2, "import_object", import_object)
    client.asked = asked
    return client


def test_pycti_alone_counts_a_rejected_object_as_imported(api):
    imported, refused = api.stix2.import_bundle_from_json(bundle(ORG, BAD), update=True)
    assert {i["id"] for i in imported} == {ORG["id"], BAD["id"]} and refused == []  # the bug


def test_a_rejected_object_is_reported_and_logged_by_id_only(api, caplog):
    with caplog.at_level(logging.ERROR):
        lost = import_bundle(api, bundle(ORG, BAD))
    assert lost == [BAD["id"]] and set(api.asked) == {ORG["id"], BAD["id"]}
    assert f"did not take 1 of 2 objects: identity {BAD['id']}" in caplog.text
    assert "not correctly formatted" not in caplog.text.split("hex_common")[-1]
    assert "import_item" not in vars(api.stix2)  # pycti's own method is back


def test_a_clean_import_reports_nothing(api, caplog):
    with caplog.at_level(logging.ERROR, logger="hex_common.stix_import"):
        assert import_bundle(api, bundle(ORG)) == []
    assert caplog.text == ""


def test_an_outage_still_raises(api, monkeypatch):
    def down(*a, **k):
        raise ConnectionError("OpenCTI is down")

    monkeypatch.setattr(api.stix2, "import_bundle_from_json", down)
    with pytest.raises(ConnectionError):
        import_bundle(api, bundle(ORG))
    assert "import_item" not in vars(api.stix2)
