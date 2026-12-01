from service_alerting import stream


def test_server_sent_events_are_parsed_and_comments_skipped():
    lines = [
        "event: connected", 'data: {"lastEventId": "1-0"}', "",
        ": heartbeat comment", "",
        "id: 2-0", "event: create", 'data: {"type": "create",', 'data: "data": {"id": "x"}}', "",
    ]  # fmt: skip
    assert list(stream.events(lines)) == [
        (None, "connected", {"lastEventId": "1-0"}),
        ("2-0", "create", {"type": "create", "data": {"id": "x"}}),
    ]


def test_find_takes_the_exact_name_only():
    class Api:
        def query(self, q, v):
            names = ["hex703 alerting old", "hex703 alerting"]
            edges = [
                {"node": {"id": f"id-{i}", "name": n, "stream_live": True}}
                for i, n in enumerate(names)
            ]  # noqa: E501
            return {"data": {"streamCollections": {"edges": edges}}}

    assert stream.find(Api()) == "id-1"


def test_an_unreadable_event_is_skipped_but_its_id_moves_the_point():
    lines = [
        "id: 5-0",
        "event: create",
        "data: {not json",
        "",
        "id: 6-0",
        "event: create",
        'data: {"a": 1}',
        "",
    ]  # noqa: E501
    assert list(stream.events(lines)) == [("5-0", None, {}), ("6-0", "create", {"a": 1})]


def test_stream_is_read_as_utf8_whatever_the_server_declares():
    class Resp:
        encoding = "ISO-8859-1"

        def raise_for_status(self):
            pass

        def iter_lines(self, decode_unicode):
            return iter([self.encoding])

    class Session:
        def get(self, *a, **k):
            return Resp()

    assert list(stream.connect(Session(), "http://x", "s", "t", None)) == ["utf-8"]


def test_a_gap_is_a_first_kept_event_newer_than_the_last_one_handled():
    assert stream.gap("1000-0", {"firstEventId": "2000-5"}) == "2000-5"
    assert stream.gap("9-0", {"firstEventId": "10-0"}) == "10-0"  # by number, not as text
    assert stream.gap("1000-3", {"firstEventId": "1000-4"}) == "1000-4"


def test_no_gap_when_the_last_event_is_still_held_or_nothing_can_be_compared():
    assert stream.gap("2000-0", {"firstEventId": "1000-0"}) is None
    assert stream.gap("2000-0", {"firstEventId": "2000-0"}) is None
    assert stream.gap(None, {"firstEventId": "2000-0"}) is None  # first start: from now
    assert stream.gap("2000-0", {}) is None
    assert stream.gap("2000-0", {"firstEventId": "junk"}) is None
    assert stream.gap("2000-0", None) is None


def test_days_since_an_event_round_up():
    day = 86_400
    assert stream.days_since("0-0", 0) == 1
    assert stream.days_since("0-0", 40 * day) == 41
