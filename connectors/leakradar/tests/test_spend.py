import io
import json
import logging
import types
import urllib.error
import urllib.parse

import pytest

from connector_leakradar import spend, stix
from connector_leakradar.client import SpendRefused

PASSWORD = "Summer2026!"
RUN = {"id": 7, "sent_at": "2026-11-01T10:00:00Z", "dataset": "stealer_logs"}
CRED = {"id": "lr-1", "url": "https://vpn.corp.example/", "username": "jdoe@corp.example",
        "is_email": True, "unlocked": False, "added_at": "2026-10-30T09:00:00Z"}  # fmt: skip
RAW = {"id": "215:x.bin/RU_1/All Passwords.txt:4", "item_type": "raw", "container_id": 215,
       "entry_path": "x.bin/RU_1/All Passwords.txt", "seq": 4}  # fmt: skip
BLOCK = f"""SOFT: Chrome
URL: https://vpn.corp.example/login
USER: jdoe
PASS: {PASSWORD}

SOFT: Firefox
URL: https://shop.other.example/
USER: someone@corp.example
PASS: Pw-two-9

SOFT: Edge
URL: https://bank.other.example/
USER: stranger
PASS: other-secret-1
"""


def report_for(item, run, value=None):
    """The OpenCTI view of a mapped finding, as pycti's report.list returns it."""
    rep = next(o for o in stix.item_objects(item, run, value) if o.type == "report")
    refs = [dict(r) for r in rep.get("external_references", [])]
    labels = [{"value": v} for v in rep.labels]
    return {
        "id": f"internal-{item['id']}",
        "name": rep.name,
        "objectLabel": labels,
        "published": json.loads(rep.serialize())["published"],
        "externalReferences": refs,
    }


class FakeOpenCTI:
    def __init__(self, reports):
        self.labels, self.bundles = [], []
        self.report = types.SimpleNamespace(list=lambda **kw: reports)
        self.stix_domain_object = types.SimpleNamespace(
            add_label=lambda id, label_name: self.labels.append((id, "+" + label_name)),
            remove_label=lambda id, label_name: self.labels.append((id, "-" + label_name)),
        )
        self.stix2 = types.SimpleNamespace(
            import_bundle_from_json=lambda b, update: self.bundles.append(b)
        )


class FakeLeakRadar:
    """Records every request; answers by path."""

    def __init__(self, answers, on_call=None):
        self.answers, self.requests, self.on_call = answers, [], on_call

    def __call__(self, request, timeout):
        if self.on_call:
            self.on_call()
        self.requests.append(request)
        answer = self.answers[urllib.parse.urlsplit(request.full_url).path]
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())


UNLOCKED = dict(CRED, unlocked=True, password=PASSWORD, password_strength=0)
ANSWERS = {
    "/notification_runs/7/leaks/unlock": {"items": [UNLOCKED]},
    "/search/raw/part": {"text": BLOCK},
}


def setup(tmp_path, reports, answers=ANSWERS, cap=5, on_call=None):
    lr = FakeLeakRadar(answers, on_call)
    paid = spend.PaidClient("t", enabled=True, opener=lr)
    ledger = spend.Ledger(str(tmp_path / "ledger.json"))
    return lr, paid, ledger, FakeOpenCTI(reports)


# --- the four refusals ---------------------------------------------------------------------


def test_switch_off_means_no_paid_client_at_all():
    with pytest.raises(SpendRefused):
        spend.PaidClient("t", enabled=False)


def test_no_approval_no_spend(tmp_path):
    lr, paid, ledger, api = setup(tmp_path, reports=[])
    assert spend.unlock_approved(api, paid, ledger, cap=5) == 0
    assert lr.requests == []


def test_daily_cap_stops_spending(tmp_path):
    lr, paid, ledger, api = setup(tmp_path, [report_for(CRED, RUN)])
    for n in range(2):
        ledger.record(f"earlier-{n}", "done")
    assert spend.unlock_approved(api, paid, ledger, cap=2) == 0
    assert lr.requests == []


def test_never_bought_twice(tmp_path):
    lr, paid, ledger, api = setup(tmp_path, [report_for(CRED, RUN)])
    assert spend.unlock_approved(api, paid, ledger, cap=5) == 1
    assert spend.unlock_approved(api, paid, ledger, cap=5) == 0  # label not yet seen as gone
    assert len(lr.requests) == 1
    assert ("internal-lr-1", "+" + spend.DONE_LABEL) in api.labels


# --- the spend itself ----------------------------------------------------------------------


def test_credential_unlock_is_one_post_with_max_1_and_no_password_kept(tmp_path, caplog):
    lr, paid, ledger, api = setup(tmp_path, [report_for(CRED, RUN)])
    with caplog.at_level(logging.DEBUG):
        spend.unlock_approved(api, paid, ledger, cap=5)
    (req,) = lr.requests
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(req.full_url).query))
    assert req.get_method() == "POST" and q == {"max": "1", "search": "jdoe@corp.example"}
    assert ledger.entries["lr-1"]["state"] == "done"
    assert ("internal-lr-1", "-locked") in api.labels  # stale label of the same Report
    assert api.labels[-2:] == [("internal-lr-1", "-" + spend.APPROVE_LABEL),
                               ("internal-lr-1", "+" + spend.DONE_LABEL)]  # fmt: skip
    (bundle,) = api.bundles
    assert "unlocked" in bundle and PASSWORD not in bundle and PASSWORD not in caplog.text


def test_ledger_is_written_before_the_call(tmp_path):
    seen = []
    path = tmp_path / "ledger.json"
    lr, paid, ledger, api = setup(
        tmp_path, [report_for(CRED, RUN)], on_call=lambda: seen.append(json.loads(path.read_text()))
    )
    spend.unlock_approved(api, paid, ledger, cap=5)
    assert seen == [{"lr-1": {"state": "committed", "at": seen[0]["lr-1"]["at"]}}]


def test_a_failed_spend_is_not_retried_and_counts_against_the_cap(tmp_path):
    err = urllib.error.HTTPError("u", 500, "x", {}, io.BytesIO(b"{}"))
    lr, paid, ledger, api = setup(tmp_path, [report_for(CRED, RUN)],
                                  {"/notification_runs/7/leaks/unlock": err})  # fmt: skip
    assert spend.unlock_approved(api, paid, ledger, cap=5) == 1
    assert spend.unlock_approved(api, paid, ledger, cap=5) == 0
    assert len(lr.requests) == 1  # one attempt, then the ledger blocks it
    assert ledger.entries["lr-1"]["state"] == "unknown" and ledger.spent_today() == 1
    assert ("internal-lr-1", "+" + spend.FAILED_LABEL) in api.labels


def test_raw_part_unlock_keeps_only_our_credentials_without_passwords(tmp_path, caplog):
    lr, paid, ledger, api = setup(tmp_path, [report_for(RAW, dict(RUN, dataset="raw_files"),
                                                        "corp.example")])  # fmt: skip
    with caplog.at_level(logging.DEBUG):
        spend.unlock_approved(api, paid, ledger, cap=5)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(lr.requests[0].full_url).query))
    assert q == {"container_id": "215", "entry_path": RAW["entry_path"], "seq": "4",
                 "auto_unlock": "true"}  # fmt: skip
    (bundle,) = api.bundles
    assert not [lab for lab in api.labels if lab[1] == "-locked"]  # a different Report: kept
    assert "vpn.corp.example" in bundle and "someone@corp.example" in bundle
    assert "stranger" not in bundle and "bank.other.example" not in bundle
    for secret in (PASSWORD, "Pw-two-9", "other-secret-1"):
        assert secret not in bundle and secret not in caplog.text


def test_only_unlock_calls_can_be_sent():
    paid = spend.PaidClient("t", enabled=True, opener=FakeLeakRadar({}))
    for method, path in [("GET", "/notification_runs/7/leaks/unlock"),
                         ("POST", "/search/advanced/unlock"), ("GET", "/profile")]:  # fmt: skip
        with pytest.raises(SpendRefused):
            paid._spend(method, path, {})


def test_report_without_locator_is_marked_failed(tmp_path):
    lr, paid, ledger, api = setup(tmp_path, [{"id": "r1", "externalReferences": []}])
    assert spend.unlock_approved(api, paid, ledger, cap=5) == 0
    assert lr.requests == [] and ("r1", "+" + spend.FAILED_LABEL) in api.labels


def test_unreadable_ledger_refuses(tmp_path):
    (tmp_path / "ledger.json").write_text("not json")
    with pytest.raises(RuntimeError):
        spend.Ledger(str(tmp_path / "ledger.json"))


def test_password_strength_scale():
    assert [spend.password_strength(p) for p in ("abc", "abcdef", "Abcdef1!", "abcdefghijkl",
                                                 "Abcdefghij1!")] == [0, 1, 3, 3, 4]  # fmt: skip


def test_locator_holds_ids_only():
    ref = json.loads(stix.locator(dict(CRED, password=PASSWORD), RUN).description)
    assert ref == {"run_id": 7, "item_id": "lr-1", "search": "jdoe@corp.example"}
