import io
import json
import logging

import pytest

from connector_leakradar import redact, score, stix
from connector_leakradar.__main__ import pull
from connector_leakradar.client import LeakRadarClient
from hex_common.watchlist import Term

PASSWORD = "Summer2026!"
RUN = {"id": 7, "sent_at": "2026-11-01T10:00:00Z", "dataset": "stealer_logs"}


# --- the score ladder ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("severity", "rel_terms", "tags", "confidence", "expected", "level"),
    [
        ("high", [Term("domain", "corp.example")], [], 100, 70, "high"),  # 70 * 1.0
        ("medium", [Term("domain", "corp.example")], [], 100, 45, "medium"),
        ("critical", [Term("domain", "corp.example")], [], 100, 90, "critical"),
        ("high", [], [], 100, 24, "low"),  # 70 * 0.35 (no match)
        ("high", [Term("keyword", "acme")], [], 100, 42, "medium"),  # 70 * 0.6
        ("high", [Term("domain", "corp.example")], ["category:employees", "credential-leak"],
         100, 82, "high"),  # tags +22 capped to +12
        ("high", [Term("domain", "corp.example")], ["category:customers"], 100, 58, "medium"),
        ("high", [Term("domain", "corp.example")], [], 50, 56, "medium"),  # x(0.6 + 0.2)
        ("info", [], ["category:customers"], 100, 0, "info"),  # never below 0
    ],
)  # fmt: skip
def test_score_ladder(severity, rel_terms, tags, confidence, expected, level):
    s, lvl, labels, _ = score.assess(
        severity, tags, confidence, ["https://vpn.corp.example/x"], "acme portal", rel_terms
    )
    assert (s, lvl) == (expected, level)
    assert f"risk:{level}" in labels and f"severity:{severity}" in labels


@pytest.mark.parametrize(
    ("term", "values", "text", "hit"),
    [
        (Term("domain", "corp.example"), ["https://vpn.corp.example/login"], "", True),
        (Term("domain", "corp.example"), ["corp.example.evil.example"], "", False),
        (Term("domain", "corp.example"), ["jdoe@corp.example"], "", True),  # email domain
        (Term("email", "ceo@corp.example"), ["CEO@corp.example"], "", True),
        (Term("email", "ceo@corp.example"), ["cfo@corp.example"], "", False),
        (Term("person", "Jane Doe"), [], "credential leak: jane doe", True),
        (Term("organization", "Acme Holding"), [], "acme holding vpn", True),
        (Term("product", "FortiGate"), [], "fortigate admin", True),
        (Term("tool", "AnyDesk"), [], "anydesk.txt", True),
        (Term("keyword", "project-x"), [], "notes project-x", True),
        (Term("keyword", "project-x"), [], "nothing here", False),
    ],
)
def test_watchlist_terms_of_each_kind(term, values, text, hit):
    rel, hits = score.relevance(values, text, [term])
    assert (rel == score.RELEVANCE[term.kind]) is hit
    assert bool(hits) is hit
    if not hit:
        assert rel == score.NO_MATCH


def test_strongest_match_wins_not_the_sum():
    terms = [Term("keyword", "vpn"), Term("domain", "corp.example")]
    assert score.relevance(["vpn.corp.example"], "vpn", terms)[0] == 1.0


@pytest.mark.parametrize(
    ("path", "severity", "tag"),
    [
        ("a.bin/RU_1_22.09.2026/All Passwords.txt", "high", "stored-passwords"),
        ("a.bin/x/Cookies/chrome.txt", "high", "session-cookies"),  # folder carries it
        ("a.bin/x/System Info.txt", "medium", "host-profile"),
        ("a.bin/passwords-host/readme.md", "high", "stored-passwords"),
        ("a.bin/x/notes.txt", "medium", None),
    ],
)
def test_raw_file_signal(path, severity, tag):
    sev, tags = score.raw_file_signal(path)
    assert sev == severity and (tag in tags if tag else tags == ())


def test_unlocked_weak_password_is_critical():
    assert score.credential_severity({"unlocked": True, "password_strength": 0}) == "critical"
    assert score.credential_severity({"unlocked": False, "password_strength": 0}) == "high"
    assert score.credential_severity({"category": "customers", "unlocked": True,
                                      "password_strength": 0}) == "medium"  # fmt: skip


def test_report_and_observables_carry_the_score():
    item = {"id": "lr-1", "url": "https://vpn.corp.example/", "username": "jdoe@corp.example",
            "is_email": True, "category": "employees"}  # fmt: skip
    objs = stix.item_objects(item, RUN, None, [Term("domain", "corp.example")])
    report = next(o for o in objs if o.type == "report")
    scores = {o.x_opencti_score for o in objs if o.type not in ("report", "identity")}
    assert len(scores) == 1 and scores.pop() >= 65
    assert {"asset-match", "risk:high", "severity:high"} <= set(report.labels)
    assert "watchlist match domain 'corp.example'" in report.description


# --- no password reaches OpenCTI, logs or errors ----------------------------------------


def test_redact_replaces_secrets_at_any_depth_and_keeps_signals():
    item = {"password": PASSWORD, "password_strength": 0, "has_password": True,
            "nested": [{"smtp_passwd": "x1"}, {"text": "USER: a PASS: b"}], "url": "u"}  # fmt: skip
    clean = redact.redact(item)
    assert PASSWORD not in json.dumps(clean) and "x1" not in json.dumps(clean)
    assert clean["password"] == redact.REDACTED and clean["nested"][1]["text"] == redact.REDACTED
    assert clean["password_strength"] == 0 and clean["has_password"] is True
    assert clean["url"] == "u"


def test_client_hands_out_items_already_redacted():
    page = {"items": [{"id": "lr-1", "username": "a@b.example", "password": PASSWORD}],
            "total": 1, "page": 1, "page_size": 100}  # fmt: skip
    client = LeakRadarClient("t", opener=lambda req, timeout: io.BytesIO(json.dumps(page).encode()))
    assert PASSWORD not in json.dumps(client.run_items(7))


class LeakyClient:
    """Like LeakRadarClient but returns raw items, to prove the mapping drops passwords too."""

    def __init__(self, items):
        self.items = items

    def notifications(self):
        return []

    def notification_runs(self, page_size):
        return [RUN]

    def run_items(self, run_id):
        return self.items


def test_no_password_in_bundle_or_logs(caplog):
    cred = {"id": "lr-1", "url": "https://vpn.corp.example/", "username": "jdoe@corp.example",
            "is_email": True, "password": PASSWORD, "unlocked": True}  # fmt: skip
    sent = []
    with caplog.at_level(logging.DEBUG):
        pull(LeakyClient([cred]), runs=1, send=sent.append)
    assert sent and PASSWORD not in sent[0] and PASSWORD not in caplog.text


def test_no_password_in_errors(caplog):
    with caplog.at_level(logging.DEBUG):
        assert pull(LeakyClient([{"id": "lr-2", "password": PASSWORD}]), runs=1) == 1
    assert "skipped" in caplog.text and PASSWORD not in caplog.text
