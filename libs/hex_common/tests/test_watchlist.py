import logging

import pytest

from hex_common import watchlist
from hex_common.watchlist import Term


def node(entity_type, main, *labels):
    return {
        "entity_type": entity_type,
        "representative": {"main": main},
        "objectLabel": [{"value": v} for v in ("hex-watch", *labels)],
    }


class FakeClient:
    """Serves pages like pycti's OpenCTIApiClient.query and records the variables."""

    def __init__(self, *pages):
        self.pages, self.calls = list(pages), []

    def query(self, query, variables):
        self.calls.append(variables)
        edges, cursor = self.pages.pop(0)
        info = {"endCursor": cursor, "hasNextPage": cursor is not None}
        return {
            "data": {"stixCoreObjects": {"edges": [{"node": n} for n in edges], "pageInfo": info}}
        }


@pytest.mark.parametrize(
    ("entity_type", "kind"),
    [
        ("Domain-Name", "domain"),
        ("Email-Addr", "email"),
        ("Individual", "person"),
        ("Organization", "organization"),
        ("Tool", "tool"),
        ("Software", "product"),
        ("Text", "keyword"),
    ],
)
def test_each_term_kind(entity_type, kind):
    assert watchlist.parse(node(entity_type, "x")) == Term(kind, "x")


def test_rule_labels():
    t = watchlist.parse(
        node(
            "Domain-Name", "a.example", "alert:telegram", "Alert:Slack ", "min-score:70", "tlp:red"
        )
    )
    assert t.alerts == {"telegram", "slack"}
    assert t.min_score == 70


def test_lowest_min_score_wins():
    assert watchlist.parse(node("Text", "k", "min-score:80", "min-score:40")).min_score == 40


@pytest.mark.parametrize(
    "bad", ["min-score:abc", "min-score:101", "min-score:", "min-score:-5", "min-score:²"]
)
def test_bad_min_score_is_ignored_and_logged(bad, caplog):
    with caplog.at_level(logging.WARNING):
        assert watchlist.parse(node("Text", "k", bad)).min_score is None
    assert bad in caplog.text


def test_severity_defaults_to_medium_and_the_highest_wins(caplog):
    assert watchlist.parse(node("Text", "k")).severity == "medium"
    t = watchlist.parse(node("Text", "k", "severity:high", "Severity:Critical", "severity:urgent"))
    assert t.severity == "critical" and "severity:urgent" in caplog.text


def test_empty_alert_channel_is_ignored():
    assert watchlist.parse(node("Text", "k", "alert:")).alerts == frozenset()


def test_read_filters_on_label_and_kinds_and_follows_pages():
    client = FakeClient(
        ([node("Domain-Name", "a.example")], "c1"), ([node("Tool", "t"), node("Text", "")], None)
    )
    assert watchlist.read(client) == [Term("domain", "a.example"), Term("tool", "t")]
    assert [c["after"] for c in client.calls] == [None, "c1"]
    filters = client.calls[0]["filters"]["filters"]
    assert {"key": ["objectLabel"], "values": ["hex-watch"]} in filters
    assert {"key": ["entity_type"], "values": list(watchlist.KINDS)} in filters
