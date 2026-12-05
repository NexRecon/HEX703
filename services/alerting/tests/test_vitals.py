import json

import pytest
import requests

from service_alerting import vitals

NOW = 1_800_000_000.0


def stats(work, system, usage=100, cache=0):
    return {"cpu_stats": {"cpu_usage": {"total_usage": work}, "system_cpu_usage": system},
            "memory_stats": {"usage": usage, "stats": {"inactive_file": cache}}}  # fmt: skip


def one(name, ident, state="running"):
    return {"Names": [f"/{name}"], "Id": ident, "State": state}


def test_cpu_is_the_work_since_the_round_before_and_memory_leaves_out_the_cache():
    usage, answers = vitals.Usage(), {}

    def read():
        urls = []

        def get(url):
            urls.append(url)
            return answers[url.split("/")[4]]

        found = usage.read(get, "http://d", [one("a", "1"), one("b", "2"), one("c", "3", "exited")])
        return found, urls

    answers.update({"1": stats(100, 1000, 500, 200), "2": stats(0, 1000)})
    found, urls = read()
    assert found == {"a": {"cpu": None, "mem": 300}, "b": {"cpu": None, "mem": 100}}
    assert urls[0] == "http://d/containers/1/stats?stream=false&one-shot=true" and len(urls) == 2
    answers.update({"1": stats(150, 1200), "2": stats(0, 1200)})
    found, _ = read()
    assert found["a"]["cpu"] == 25.0 and found["b"]["cpu"] == 0.0
    answers.update({"1": stats(10, 1400), "2": stats(900, 1400)})  # 1 was restarted: counts anew
    found, _ = read()
    assert found["a"]["cpu"] is None and found["b"]["cpu"] == 100.0


def test_one_container_that_cannot_answer_is_skipped_a_time_out_ends_the_round():  # #280
    usage, asked = vitals.Usage(), []

    def gone_then_ok(url):
        asked.append(url)
        if "/1/" in url:
            raise requests.HTTPError("404: stopped since the list")
        return stats(0, 1000)

    found = usage.read(gone_then_ok, "http://d", [one("a", "1"), one("b", "2")])
    assert found == {"b": {"cpu": None, "mem": 100}} and len(asked) == 2  # b still has numbers
    for stop in (requests.Timeout("slow"), requests.ConnectionError("refused")):
        asked.clear()

        def fail(url, stop=stop):
            asked.append(url)
            raise stop

        assert usage.read(fail, "http://d", [one("a", "1"), one("b", "2")]) == {}
        assert len(asked) == 1


def test_a_round_of_numbers_stops_at_its_deadline():  # #280
    usage, asked, ticks = vitals.Usage(), [], iter([0, 0, 5, 31, 31])

    def get(url):
        asked.append(url)
        return stats(0, 1000)

    listing = [one("a", "1"), one("b", "2"), one("c", "3")]
    found = usage.read(get, "http://d", listing, clock=lambda: next(ticks), budget=30)
    assert list(found) == ["a", "b"] and len(asked) == 2


def test_numbers_of_another_shape_are_left_out():
    usage = vitals.Usage()
    for odd in ({}, {"cpu_stats": {}}, [], None):
        assert usage.read(lambda url: odd, "http://d", [one("a", "1")]) == {}  # noqa: B023
    assert usage.before == {}


def proc(path, stat, mem="MemTotal: 1000 kB\nMemAvailable: 250 kB\n"):
    (path / "stat").write_text(f"cpu  {stat} 0 0\ncpu0 1\n")
    (path / "meminfo").write_text(mem)
    (path / "loadavg").write_text("1.50 1 1 1/1 1\n")
    (path / "uptime").write_text("3600.5 1\n")


def test_the_pc_itself(tmp_path):
    host = vitals.Host(str(tmp_path))
    assert host.read() is None
    proc(tmp_path, "100 0 100 700 100 0 0 0")
    first = host.read()
    assert first == {"cpu": None, "mem": 75.0, "mem_total": 1_024_000, "load": 1.5, "up": 3600.5}
    proc(tmp_path, "125 0 125 800 150 0 0 0")  # 200 more, 150 of them idle or waiting for a disk
    assert host.read()["cpu"] == 25.0
    proc(tmp_path, "1 0 1 1 1 0 0 0")  # counted anew
    assert host.read()["cpu"] is None
    for odd in ("", "MemTotal: x kB\nMemAvailable: 1 kB\n"):
        proc(tmp_path, "1 0 1 1 1 0 0 0", odd)
        assert host.read() is None


@pytest.mark.parametrize("text", ["", "{", "[]", "null", "{}", '{"at": "x"}', '{"at": true}',
                                  '{"at": NaN}', '{"at": 1' + "0" * 400 + "}"])  # fmt: skip
def test_a_backup_file_of_another_shape_is_none(tmp_path, text):
    path = tmp_path / "backup.json"
    assert vitals.backup(path) is None
    path.write_text(text)
    assert vitals.backup(path) is None


def test_an_old_backup_or_none_is_a_problem():
    def problem(hours_ago, limit=26, running=0.0):
        last = None if hours_ago is None else {"at": NOW - hours_ago * 3600}
        return vitals.backup_problem(last, limit, NOW, running)

    assert problem(1) == problem(26) == {}
    assert problem(27.5) == {"backup": ("health.backup.old", {"hours": 27, "max": 26})}
    assert problem(999, limit=0) == problem(None, limit=0, running=1e9) == {}  # not watched
    assert problem(None, running=26 * 3600) == {}  # the monitor runs not long enough to know
    assert problem(None, running=26 * 3600 + 1) == {"backup": ("health.backup.none", {"hours": 26})}
    assert problem(-5) == {}  # a clock set back


def test_alerts_that_stay_unsent_are_counted_and_become_a_problem(tmp_path):
    waiting, folder = vitals.Waiting(), tmp_path / "alerting"
    path = folder / "outbox.json"
    assert waiting.read(path, NOW) is None  # not mounted
    folder.mkdir()
    assert waiting.read(path, NOW) == 0 and waiting.problem(0, NOW) == {}
    path.write_text(json.dumps([
        {"dest": ["telegram", "-1"], "items": [["t", "l"], ["t", "l"]], "extra": 3},
        {"dest": ["telegram", "-2"], "items": []}]))  # fmt: skip
    n = waiting.read(path, NOW)
    assert n == 5 and waiting.problem(n, NOW + 1799) == {}
    assert waiting.read(path, NOW + 1800) == 5  # still the first time it was seen
    assert waiting.problem(5, NOW + 1800) == {
        "outbox": ("health.outbox.stuck", {"n": 5, "minutes": 30})
    }
    path.write_text("[]")
    assert waiting.read(path, NOW + 2000) == 0 and waiting.since is None
    for odd in ("{", "5", '[{"items": 1}]', "[1]", '[{"items": [], "extra": Infinity}]',
                "[" * 100_000 + "]" * 100_000):  # fmt: skip  # #280: these must not stop it
        path.write_text(odd)
        assert waiting.read(path, NOW) is None and waiting.problem(None, NOW) == {}


def test_a_week_of_hours_keeps_the_worst_of_each():
    hour = 1_800_000_000.0 - 1_800_000_000.0 % 3600
    week = vitals.hours([], set(), hour + 10)
    assert week == [{"at": hour, "bad": []}]
    week = vitals.hours(week, {"container:x", "elastic:status"}, hour + 70)
    week = vitals.hours(week, set(), hour + 3599)  # good again, bad once in this hour
    assert week == [{"at": hour, "bad": ["containers", "elastic"]}]
    week = vitals.hours(week, {"opencti", "backup", "outbox"}, hour + 3 * 3600)
    assert week[-1]["bad"] == ["connectors", "queues", "backup", "alerts"] and len(week) == 2
    assert vitals.hours([], {"elastic"}, hour)[0]["bad"] == ["elastic", "disk"]
    assert vitals.hours([], {"elastic:disk"}, hour)[0]["bad"] == ["disk"]
    assert vitals.hours([], {"docker"}, hour)[0]["bad"] == ["containers"]
    assert vitals.hours([], {"queue:x"}, hour)[0]["bad"] == ["queues"]
    for i in range(400):
        week = vitals.hours(week, set(), hour + (10 + i) * 3600)
    assert len(week) == vitals.WEEK and week[0]["at"] == hour + (409 - 167) * 3600
    assert vitals.hours(week, set(), hour) == [{"at": hour, "bad": []}]  # a clock set back


def test_a_restart_keeps_the_week():
    kept = [{"at": 3600.0, "bad": ["disk"]}]
    assert vitals.load_hours({"hours": kept}) == kept
    odd = [{"at": 1, "bad": ["disk", "x", 5]}, {"at": "x", "bad": []}]
    assert vitals.load_hours({"hours": odd}) == [{"at": 1.0, "bad": ["disk"]}]
    for odd in (None, {}, [], {"hours": 5}, {"hours": [1]}, {"hours": [{"at": 1}]}):
        assert vitals.load_hours(odd) == []


def test_steady_delivery_is_never_stuck_only_an_oldest_alert_that_stays(tmp_path):  # #280
    waiting, path = vitals.Waiting(), tmp_path / "outbox.json"

    def box(*items):
        path.write_text(
            json.dumps([{"dest": ["telegram", "-1"], "items": [[i, i] for i in items]}])
        )

    box("a", "b")
    assert waiting.read(path, NOW) == 2
    box("b", "c")  # a went out, c came in: as many waiting, but delivery goes on
    assert waiting.read(path, NOW + 1700) == 2
    assert waiting.problem(2, NOW + 1900) == {}  # the oldest has waited 200 s, not 1900
    box("b", "c", "d")  # new ones behind the same oldest do not reset it
    assert waiting.read(path, NOW + 3500) == 3 and waiting.problem(3, NOW + 3500) == {
        "outbox": ("health.outbox.stuck", {"n": 3, "minutes": 30})
    }


def test_one_destination_that_delivers_does_not_hide_one_that_is_stuck(tmp_path):  # #280
    waiting, path = vitals.Waiting(), tmp_path / "outbox.json"

    def boxes(stuck, moving):
        one = {"dest": ["telegram", "-1"], "items": [[stuck, stuck]]}
        two = {"dest": ["telegram", "-2"], "items": [[moving, moving]]}
        path.write_text(json.dumps([one, two]))

    boxes("s", "a")
    waiting.read(path, NOW)
    boxes("s", "b")  # -2 delivers, -1 does not
    n = waiting.read(path, NOW + 1800)
    assert waiting.problem(n, NOW + 1800) == {
        "outbox": ("health.outbox.stuck", {"n": 2, "minutes": 30})
    }
