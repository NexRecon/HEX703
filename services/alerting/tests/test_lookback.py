import logging
from datetime import UTC, datetime

from hex_common.watchlist import Term
from service_alerting import __main__ as app
from service_alerting import lookback

DOMAIN = Term("domain", "example.com", alerts=frozenset({"soc"}))
SILENT = Term("keyword", "acme", alerts=frozenset())
KNOWN = {"soc": [("log", "x")]}
NOW = datetime(2026, 11, 17, tzinfo=UTC)


def node(i, main, secondary=None, labels=()):
    return {"id": f"internal-{i}", "standard_id": f"report--{i}", "entity_type": "Report",
            "representative": {"main": main, "secondary": secondary},
            "objectLabel": [{"value": v} for v in labels], "confidence": 80}  # fmt: skip


class Api:
    def __init__(self, nodes, total=None):
        self.nodes, self.total, self.calls = nodes, total, []

    def query(self, q, v):
        self.calls.append(v)
        edges = [{"node": n} for n in self.nodes]
        return {"data": {"stixCoreObjects": {"edges": edges,
                "pageInfo": {"globalCount": self.total or len(self.nodes)}}}}  # fmt: skip


def run(api, terms, state, cap=20):
    sent = []
    n = app.look_back(
        api, terms, KNOWN, state, lambda a, d, stored: sent.append((a.object_id, stored)), 30, cap
    )  # noqa: E501
    return n, sent


def test_searches_the_window_and_confirms_fuzzy_hits(tmp_path):
    api = Api(
        [node(1, "Leak at vpn.example.com"), node(2, "examples of commerce")]
    )  # 2: fuzzy only  # noqa: E501
    found, searched = lookback.stored_alerts(api, DOMAIN, 30, now=NOW)
    assert [a.object_id for a in found] == ["internal-1"] and searched == 2
    f = api.calls[0]["filters"]["filters"][0]
    assert (f["key"], f["operator"], f["values"]) == (
        ["created_at"],
        "gte",
        ["2026-10-18T00:00:00+00:00"],
    )  # noqa: E501
    assert api.calls[0]["search"] == "example.com"


def test_alerts_once_marked_stored_and_each_term_is_looked_back_once(tmp_path):
    state = app.State(tmp_path / "s.json")
    api = Api([node(1, "example.com breach")])
    assert run(api, [DOMAIN], state) == (1, [("internal-1", True)])
    assert run(api, [DOMAIN], state) == (0, [])  # already checked: not searched again
    assert len(api.calls) == 1


def test_checked_terms_survive_a_restart(tmp_path):
    path = tmp_path / "s.json"
    first = app.State(path)
    run(Api([node(1, "example.com")]), [DOMAIN], first)
    first.save()
    api = Api([node(1, "example.com")])
    assert run(api, [DOMAIN], app.State(path)) == (0, []) and api.calls == []


def test_an_object_already_alerted_live_is_not_sent_again(tmp_path):
    state = app.State(tmp_path / "s.json")
    state.raised.add("domain:example.com|report--1")
    assert run(Api([node(1, "example.com")]), [DOMAIN], state) == (0, [])


def test_cap_per_term_and_the_rest_is_counted(tmp_path, caplog):
    state = app.State(tmp_path / "s.json")
    nodes = [node(i, f"example.com item {i}") for i in range(5)]
    with caplog.at_level(logging.WARNING):
        n, sent = run(Api(nodes, total=900), [DOMAIN], state, cap=2)
    assert n == 2 and [o for o, _ in sent] == ["internal-0", "internal-1"]
    assert "3 more stored objects match" in caplog.text
    assert "only the newest 500 of 900 search hits" in caplog.text


def test_terms_without_alert_rules_are_not_searched(tmp_path):
    api = Api([node(1, "acme")])
    assert run(api, [SILENT], app.State(tmp_path / "s.json")) == (0, []) and api.calls == []


def test_watchlist_objects_found_in_storage_raise_nothing(tmp_path):
    api = Api([node(1, "example.com", labels=["hex-watch"])])
    assert run(api, [DOMAIN], app.State(tmp_path / "s.json")) == (0, [])


def test_a_failing_term_is_skipped_and_retried_later_without_stopping_the_others(tmp_path):
    other = Term("keyword", "zeta", alerts=frozenset({"soc"}))

    class Flaky(Api):
        def query(self, q, v):
            if v["search"] == "zeta":
                raise ConnectionError("OpenCTI down")
            return super().query(q, v)

    path = tmp_path / "s.json"
    assert run(Flaky([node(1, "example.com")]), [other, DOMAIN], app.State(path))[0] == 1
    saved = app.State(path)
    assert saved.checked == {"domain:example.com"}  # zeta stays unchecked: retried next read
    assert saved.raised == {"domain:example.com|report--1"}
