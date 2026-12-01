import re
from datetime import UTC, datetime

import pytest

from service_settings import dashboard as d

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC).timestamp()


def plain(text):
    return text.replace("\u2068", "").replace("\u2069", "")


@pytest.mark.parametrize(("value", "cls", "shown", "word"), [
    (0.0, "good", "0%", "Normal"), (74.4, "good", "74%", "Normal"), (74.6, "warn", "75%", "High"),
    (75.0, "warn", "75%", "High"),
    (90.0, "bad", "90%", "Very high"), (250.0, "bad", "100%", "Very high"),
    (-3.0, "good", "0%", "Normal"), (None, "unknown", "?", "Unknown"),
])  # fmt: skip
def test_a_gauge_says_its_state_in_words_too(value, cls, shown, word):
    html = d.gauge("CPU", value, "<note>", "en")
    assert f'class="card gauge {cls}"' in html and f">{shown}</text>" in html
    assert f">{word}</div>" in html and "&lt;note&gt;" in html
    filled = re.search(r'class="fill".*?stroke-dasharray="([0-9.]+)', html)
    whole = float(re.search(r'class="track".*?stroke-dasharray="([0-9.]+)', html)[1])
    if value is None or value <= 0:
        assert filled is None  # nothing drawn: not a small something
    else:
        assert abs(float(filled[1]) / whole - min(value, 100) / 100) < 0.01


def test_a_chart_breaks_where_nothing_was_read_and_tells_each_half_hour():
    points = [(NOW - 86_500, 99.0), (NOW - 7200, 40.0), (NOW - 6900, 60.0), (NOW - 6600, None),
              (NOW - 6300, 20.0), (NOW - 600, 10.0), (NOW, 30.0), (NOW + 60, 88.0)]  # fmt: skip
    html = plain(d.chart("<CPU>", points, 31.4, NOW, "en", True))
    assert html.count('class="line"') == 3 and html.count('class="area"') == 2
    assert "at most 60% in 24 hours" in html and ">31%<" in html  # 99 is older, 88 is later
    assert "&lt;CPU&gt;" in html and "<CPU>" not in html
    tips = re.findall(r"<title>(.*?)</title>", html)
    assert len(tips) == 48 and "10:00 UTC  20% - 60%" in tips and "11:00 UTC  Unknown" in tips
    ys = re.findall(r'class="axis end".*?>([0-9,]+)<', html)
    assert ys == ["0", "50", "100"]


def test_a_chart_without_any_value_is_unknown_not_zero():
    html = plain(d.chart("CPU", [(NOW - 300, None)], None, NOW, "en", True))
    assert 'class="line"' not in html and 'class="end"' not in html and ">Unknown<" in html


@pytest.mark.parametrize(("most", "top"), [(0.0, 1), (1.0, 1), (3.0, 5), (7.0, 10), (1200.0, 2000),
                                          (99_999.0, 100_000)])  # fmt: skip
def test_the_axis_ends_on_a_round_number_above_the_most(most, top):
    assert d.top_of([most], False) == top
    assert d.top_of([most], True) == 100


def test_the_week_shows_good_bad_and_not_watched():
    hour = NOW
    hours = [{"at": hour - k * 3600, "bad": []} for k in range(100)]
    hours[3]["bad"] = ["disk"]
    html = plain(d.week([("disk", "<Disk>"), ("elastic", "Elastic")], hours, NOW + 5, "en"))
    strips = re.findall(r'<div class="strip">.*?</div>', html, re.S)
    assert len(strips) == 2
    states = re.findall(r'<rect class="(\w+)"', strips[0])
    assert states == ["unknown", "good", "bad", "good"]
    widths = [float(w) for w in re.findall(r'width="([0-9.]+)"', strips[0])]
    assert abs(sum(widths) + 4 * 2 - 1000) < 0.1  # a 2 wide gap each: nothing lost
    assert "99.0% good" in strips[0] and "100.0% good" in strips[1]
    assert "Wed 02 Dec 09:00 - Wed 02 Dec 10:00 UTC  Problem" in strips[0]
    assert "&lt;Disk&gt;" in html
    nobody = plain(d.week([("disk", "Disk")], [], NOW, "en"))
    assert re.findall(r'<rect class="(\w+)"', nobody) == ["unknown"] and "? good" in nobody
    days = re.findall(r"<span style=\"left:([0-9.]+)%\">(\w+ \d+)</span>", html)
    assert [n for _, n in days] == ["Thu 26", "Fri 27", "Sat 28", "Sun 29", "Mon 30", "Tue 01",
                                    "Wed 02"]  # fmt: skip
    assert abs(float(days[-1][0]) - 100 * (168 - 13) / 168) < 0.01  # 13 hours before the end


def test_the_bars_are_the_largest_in_order_with_their_value():
    found = [
        {"name": f"hex703-{n}-1", "state": "running", "cpu": c, "mem": m}
        for n, c, m in (("a", 1.0, 2**30), ("b", 9.0, 3 * 2**30), ("<c>", None, None))
    ]
    found += [{"name": f"hex703-worker-{k}", "state": "running", "cpu": 0.0, "mem": k * 1000}
              for k in range(1, 12)]  # fmt: skip
    html = plain(d.usage({"containers": found}, "en", False))
    mem, cpu = html.split('<section class="card bars">')[1:]
    names = re.findall(r'bar-name">(.*?)<', mem)
    assert names[:3] == ["b", "a", "worker-11"] and len(names) == d.TOP
    assert re.findall(r"width:([0-9.]+)%", mem)[:2] == ["100.0", "33.3"]
    assert re.findall(r'bar-value">(.*?)<', mem)[:2] == ["3.0 GB", "1.0 GB"]
    assert re.findall(r'bar-value">(.*?)<', cpu)[:2] == ["9.0%", "1.0%"]
    assert "c&gt;" not in html  # no number: not drawn as zero
    assert html.count("Unknown") == 0
    for stale, parts in ((True, {"containers": found}), (False, {}), (False, {"containers": None})):
        assert d.usage(parts, "en", stale).count("Unknown: not checked") == 2


def test_tiles():
    parts = {"backup": {"at": NOW - 5.5 * 3600, "bytes": 2_200_000_000, "seconds": 430, "kept": 7},
             "waiting": 3, "connectors": [{"queue": 1200}, {"queue": 34}],
             "containers": [{"state": "running"}, {"state": "exited"}]}  # fmt: skip

    def tiles(keys=(), stale=False, parts=parts):
        html = plain(d.tiles(parts, set(keys), NOW, "en", stale))
        return re.findall(r'class="card tile (\w+)".*?tile-value">(.*?)<.*?hint">(.*?)<', html)

    assert tiles() == [
        ("good", "5 hours ago", "2.0 GB · took 7 min · 7 kept"),
        ("good", "3", "waiting to be sent"), ("good", "1,234", "in OpenCTI&#x27;s queues"),
        ("good", "1 / 2", "containers running"),
    ]  # fmt: skip
    keys = ["backup", "outbox", "queue:x", "container:y"]
    assert [x[0] for x in tiles(keys)] == ["bad"] * 4
    assert [x[:2] for x in tiles(stale=True)] == [("unknown", "5 hours ago")] + [
        ("unknown", "Unknown")] * 3  # fmt: skip
    assert [x[:2] for x in tiles(parts={})] == [("unknown", "Unknown")] * 4
    assert tiles(["backup"], parts={})[0][:2] == ("bad", "Unknown")  # never reported


@pytest.mark.parametrize(("seconds", "text"), [
    (-5, "0 min"), (59, "0 min"), (119 * 60, "119 min"), (2 * 3600, "2 hours"),
    (47 * 3600, "47 hours"), (48 * 3600, "2 days")])  # fmt: skip
def test_a_span_is_one_unit(seconds, text):
    assert plain(d.span(seconds, "en")) == text


@pytest.mark.parametrize(("n", "text"), [(0, "0 B"), (1023, "1023 B"), (2048, "2 KB"),
                                         (1.5 * 2**30, "1.5 GB"), (3 * 2**40, "3.0 TB"),
                                         ])  # fmt: skip
def test_sizes(n, text):
    assert d.size(n) == text


@pytest.mark.parametrize("value", [None, True, "1", float("nan"), float("inf"), 10**400, [1], -1,
                                   1.7e308, -0.5])  # fmt: skip
def test_what_is_not_a_number_is_none(value):
    assert d.number(value) is None


def test_arabic_has_every_text():
    parts = {"host": {"cpu": 1.0, "mem": 2.0, "mem_total": 3, "load": 4.0, "up": 5},
             "backup": {"at": NOW, "bytes": 1, "seconds": 1, "kept": 1}, "waiting": 0,
             "containers": [], "connectors": [], "disk": 1.0}  # fmt: skip
    for html in (d.gauges(parts, set(), "ar", False), d.tiles(parts, set(), NOW, "ar", False),
                 d.week([("disk", "x")], [], NOW, "ar"), d.usage(parts, "ar", False),
                 d.charts([], parts, NOW, "ar", False)):  # fmt: skip
        assert re.search("[\u0600-\u06ff]", html)


def test_when_the_monitor_stopped_nothing_is_shown_as_now():
    parts = {"host": {"cpu": 11.0, "mem": 22.0, "mem_total": 3, "load": 4.0, "up": 5}, "disk": 33.0,
             "connectors": [{"queue": 44}]}  # fmt: skip
    fresh = plain(d.gauges(parts, set(), "en", False) + d.charts([], parts, NOW, "en", False))
    stale = plain(d.gauges(parts, set(), "en", True) + d.charts([], parts, NOW, "en", True))
    for value in ("11%", "22%", "33%", "44"):
        assert f">{value}<" in fresh and f">{value}<" not in stale
    assert stale.count(">Unknown<") == 3 + 4 and stale.count('gauge unknown"') == 3


def test_names_and_labels_are_escaped_and_replicas_keep_their_number():
    assert "&lt;x&gt;" in d.tile("<x>", "<y>", "<z>") and "<x>" not in d.tile("<x>", "<y>", "<z>")
    assert "&lt;y&gt;" in d.tile("", "<y>", "") and "&lt;z&gt;" in d.tile("", "", "<z>")
    assert "&lt;x&gt;" in d.gauge("<x>", 1.0, "", "en") and "<x>" not in d.gauge(
        "<x>", 1.0, "", "en"
    )
    assert "<x>" not in d.hero("good", "<x>", "<y>") and "<y>" not in d.hero("good", "<x>", "<y>")
    assert d.short(["hex703-redis-1", "hex703-worker-1", "hex703-worker-2", "other"]) == {
        "hex703-redis-1": "redis", "hex703-worker-1": "worker-1", "hex703-worker-2": "worker-2",
        "other": "other"}  # fmt: skip


def test_the_gauges_say_their_value_aloud_and_the_disk_follows_the_monitor():
    parts = {"host": {"cpu": 12.0, "mem": 80.0, "mem_total": 66e9, "load": 2.75, "up": 220000},
             "disk": 87.0}  # fmt: skip
    html = plain(d.gauges(parts, set(), "en", False))
    said = re.findall(r'aria-label="(.*?)"', html)
    assert said == ["CPU of the PC: 12%", "Memory of the PC: 80%",
                                                      "Data disk: 87%"]  # fmt: skip
    assert re.findall(r"card gauge (\w+)", html) == ["good", "warn", "warn"]
    assert ["Load 2.8" in html, "of 61.5 GB" in html, "PC on for 2 days" in html] == [True] * 3
    html = d.gauges(parts, {"elastic:disk"}, "en", False)
    assert re.findall(r"card gauge (\w+)", html) == ["good", "warn", "bad"]
    assert html.count("rotate(135 50 50)") == 6  # the ring is open at the bottom


def test_the_most_of_a_chart_is_never_less_than_now_and_its_labels_fit():
    html = plain(d.chart("CPU", [(NOW - 300, 1.0)], 12.0, NOW, "en", True))
    assert "12%" in html and "at most 12% in 24 hours" in html
    html = d.chart("Queue", [(NOW, 400_000.0)], 400_000.0, NOW, "en", False)
    assert ">500,000</text>" in html
    ends = re.findall(r'class="axis end" x="([0-9.]+)"', html)
    assert min(float(x) for x in ends) > 6.2 * len("500,000")


def test_a_chart_joins_points_up_to_a_quarter_hour_apart_and_ends_at_the_last_one():
    joined = d.chart("CPU", [(NOW - 900 * k, 10.0 * k) for k in (2, 1, 0)], 0.0, NOW, "en", True)
    assert joined.count('class="line"') == 1 and joined.count('class="area"') == 1
    assert re.search(r'class="end" cx="512.0" cy="130.0"', joined)  # right edge, at zero
    apart = d.chart("CPU", [(NOW - 1001, 1.0), (NOW, 1.0)], 0.0, NOW, "en", True)
    assert apart.count('class="line"') == 2


def test_a_queue_that_is_no_count_is_unknown_not_a_crash():
    for odd in (10**400, 1.7e308, float("inf"), float("nan"), -5, "x", None):
        parts = {"connectors": [{"queue": 5}, {"queue": odd}], "containers": []}
        tiles = plain(d.tiles(parts, set(), NOW, "en", False))
        assert 'Queues</div><div class="tile-value">Unknown' in tiles
        history = [{"at": NOW, "queue": odd}]
        assert "Messages waiting" in d.charts(history, parts, NOW, "en", False)


def test_a_backup_from_the_future_is_unknown():
    def tile(at, keys=()):
        html = plain(d.tiles({"backup": {"at": at}}, set(keys), NOW, "en", False))
        return re.search(r'card tile (\w+)".*?tile-value">(.*?)<', html).groups()

    assert tile(NOW + 3601) == ("unknown", "Unknown") and tile(NOW + 60) == ("good", "0 min ago")
    assert tile(NOW + 3601, ["backup"]) == ("bad", "Unknown")


def test_bad_hours_differ_by_shape_and_are_counted():
    hours = [{"at": NOW, "bad": ["disk"]}, {"at": NOW - 3600, "bad": []}]
    html = plain(d.week([("disk", "Disk")], hours, NOW, "en"))
    shapes = dict(re.findall(r'<rect class="(\w+)"[^>]*? height="(\d+)"', html))
    assert len(set(shapes.values())) == 3 and int(shapes["bad"]) > int(shapes["good"])
    assert "Disk: 50.0% good, 1 hours with a problem" in html


def test_container_names_are_escaped():
    found = [{"name": "hex703-<b>-1", "state": "running", "cpu": 1.0, "mem": 5}]
    html = d.usage({"containers": found}, "en", False)
    assert "&lt;b&gt;" in html and "<b>" not in html
    assert re.search(r"width:20.0%", html)  # 1% of at least 5: a quiet PC is not drawn as busy
