import logging
from types import SimpleNamespace

import pytest

from hex_common.watchlist import Term
from service_alerting import __main__ as app

DOMAIN = Term("domain", "example.com", alerts=frozenset({"soc", "nobody"}))
KNOWN = {"soc": [("telegram", "-100123")]}


def create(event_id, obj_id, text):
    return (
        event_id,
        "create",
        {"type": "create", "data": {"id": obj_id, "type": "report", "name": text}},
    )  # noqa: E501


def test_each_alert_is_raised_once_even_when_the_object_comes_again(tmp_path):
    state, sent = app.State(tmp_path / "s.json"), []
    deliver = lambda a, d: sent.append((a.key, d))  # noqa: E731
    assert (
        app.handle(create("1-0", "report--1", "example.com leak"), [DOMAIN], KNOWN, state, deliver)
        == 1
    )  # noqa: E501
    assert (
        app.handle(create("2-0", "report--1", "example.com leak"), [DOMAIN], KNOWN, state, deliver)
        == 0
    )  # noqa: E501
    assert sent == [("domain:example.com|report--1", {"soc": [("telegram", "-100123")]})]
    assert state.last_event == "2-0"


def test_raised_once_survives_a_restart(tmp_path):
    path, sent = tmp_path / "s.json", []
    first = app.State(path)
    app.handle(
        create("1-0", "report--1", "example.com"),
        [DOMAIN],
        KNOWN,
        first,
        lambda a, d: sent.append(a),
    )  # noqa: E501
    first.save()
    again = app.State(path)
    assert again.last_event == "1-0"
    assert (
        app.handle(
            create("2-0", "report--1", "example.com"),
            [DOMAIN],
            KNOWN,
            again,
            lambda a, d: sent.append(a),
        )
        == 0
    )  # noqa: E501
    assert len(sent) == 1


def test_rule_changes_apply_to_the_next_event_without_a_restart(tmp_path):
    state, sent = app.State(tmp_path / "s.json"), []
    deliver = lambda a, d: sent.append(a.term)  # noqa: E731
    app.handle(create("1-0", "report--1", "acme breach"), [], KNOWN, state, deliver)
    acme = Term("organization", "Acme", alerts=frozenset({"soc"}))
    app.handle(
        create("2-0", "report--2", "acme breach"), [acme], KNOWN, state, deliver
    )  # term added  # noqa: E501
    assert sent == ["organization 'Acme'"]


def test_updates_and_other_events_raise_nothing_but_move_the_point(tmp_path):
    state = app.State(tmp_path / "s.json")
    upd = (
        "3-0",
        "update",
        {"type": "update", "data": {"id": "report--9", "type": "report", "name": "example.com"}},
    )  # noqa: E501
    assert app.handle(upd, [DOMAIN], KNOWN, state, lambda a, d: None) == 0
    assert app.handle((None, "heartbeat", {}), [DOMAIN], KNOWN, state, lambda a, d: None) == 0
    assert state.last_event == "3-0"


def test_unconfigured_channel_is_warned_about(tmp_path, caplog):
    state = app.State(tmp_path / "s.json")
    with caplog.at_level(logging.WARNING):
        app.handle(
            create("1-0", "report--1", "example.com"), [DOMAIN], KNOWN, state, lambda a, d: None
        )  # noqa: E501
    assert "alert:nobody names no ALERT_CHANNEL_NOBODY" in caplog.text


def test_a_failed_delivery_marks_nothing_raised_and_keeps_the_event_for_a_retry(tmp_path):
    import pytest

    state = app.State(tmp_path / "s.json")
    state.last_event = "1-0"

    def down(a, d):
        raise RuntimeError("OpenCTI down")

    with pytest.raises(RuntimeError):
        app.handle(create("2-0", "report--1", "example.com leak"), [DOMAIN], KNOWN, state, down)
    assert state.raised == set() and state.last_event == "1-0"


@pytest.mark.parametrize(("stream_id", "beats"), [("s1", 1), (None, 0)])
def test_reading_the_stream_is_the_heartbeat_also_when_it_is_quiet(
    stream_id, beats, tmp_path, monkeypatch
):
    token = tmp_path / "token"
    token.write_text("t")
    monkeypatch.setenv("OPENCTI_TOKEN_FILE", str(token))
    monkeypatch.setenv("ALERT_STATE_FILE", str(tmp_path / "s.json"))
    monkeypatch.setenv("ALERT_CODES_FILE", str(tmp_path / "c.json"))
    monkeypatch.setattr(app.pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(app.channels, "read", dict)
    monkeypatch.setattr(app.send, "outbox", lambda *a: SimpleNamespace(langs=("en",)))
    monkeypatch.setattr(app.watchlist, "read", lambda api: [])
    monkeypatch.setattr(app.stream, "find", lambda api: stream_id)
    monkeypatch.setattr(app.stream, "connect", lambda *a: [])
    clock = iter(range(0, 10_000, 11))  # every look at the clock is 11 s later
    monkeypatch.setattr(app.time, "monotonic", lambda: next(clock))

    class Stop(BaseException):
        pass

    def events(lines):
        yield "1-0", "heartbeat", {}
        raise Stop

    def sleep(_):
        raise Stop

    done = []
    monkeypatch.setattr(app.stream, "events", events)
    monkeypatch.setattr(app.heartbeat, "beat", done.append)
    started = []
    monkeypatch.setattr(app.heartbeat, "start", started.append)
    monkeypatch.setattr(app.time, "sleep", sleep)
    with pytest.raises(Stop):
        app.main()
    assert len(done) == beats
    assert started == [app.BEAT]


@pytest.mark.parametrize(
    ("first", "fails", "looks"),
    [
        ("5000-0", 0, [30, 30, 41, 30]),  # start, refresh, the gap, then the usual span
        ("5000-0", 1, [30, 30, 41, 41, 30]),  # a term that failed is retried over the gap's span
        ("500-0", 0, [30, 30, 30]),
        (None, 0, [30, 30, 30]),
    ],
)
def test_a_trimmed_stream_looks_back_again_over_every_alerting_term(
    first, fails, looks, tmp_path, monkeypatch, caplog
):
    token = tmp_path / "token"
    token.write_text("t")
    state = tmp_path / "s.json"
    state.write_text('{"last_event": "1000-0", "raised": [], "checked": ["domain:example.com"]}')
    monkeypatch.setenv("OPENCTI_TOKEN_FILE", str(token))
    monkeypatch.setenv("ALERT_STATE_FILE", str(state))
    monkeypatch.setenv("ALERT_CODES_FILE", str(tmp_path / "c.json"))
    monkeypatch.setenv("ALERT_WATCHLIST_REFRESH_SECONDS", "0")
    monkeypatch.setattr(app.pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(app.channels, "read", dict)
    monkeypatch.setattr(app.send, "outbox", lambda *a: SimpleNamespace(langs=("en",)))
    monkeypatch.setattr(app.watchlist, "read", lambda api: [DOMAIN])
    monkeypatch.setattr(app.stream, "find", lambda api: "s1")
    monkeypatch.setattr(app.stream, "connect", lambda *a: [])
    monkeypatch.setattr(app.heartbeat, "start", lambda *a: None)
    monkeypatch.setattr(app.time, "time", lambda: 1 + 40 * 86_400)  # 40 days after "1000-0"
    calls = []

    failing = [fails]

    def look_back(api, terms, known, st, deliver, days, cap):
        calls.append((days, set(st.checked)))
        if days > 30 and failing[0]:  # the term's search fails during the gap look-back
            failing[0] -= 1
            return
        st.checked.add("domain:example.com")

    monkeypatch.setattr(app, "look_back", look_back)

    class Stop(BaseException):
        pass

    def events(lines):
        yield None, "connected", {} if first is None else {"firstEventId": first}
        for i in range(1 + fails):  # each later event reads the watchlist again (refresh 0)
            yield f"6000-{i}", "heartbeat", {}
        raise Stop

    monkeypatch.setattr(app.stream, "events", events)
    with pytest.raises(Stop):
        app.main()
    assert [days for days, _ in calls] == looks
    if 41 in looks:  # the term already looked back is searched again
        assert calls[looks.index(41)][1] == set()
        assert "no longer holds the events after 1000-0" in caplog.text
