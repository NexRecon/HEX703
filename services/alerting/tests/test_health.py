import json
from datetime import UTC, datetime

from service_alerting import health, vitals
from service_alerting.health import (
    Tracker,
    check,
    connectors,
    containers,
    elastic,
    listed_connectors,
    listed_containers,
    load_history,
    sample,
    say,
    stuck_runs,
)


def en(problems):
    return {k: say(v) for k, v in problems.items()}


def box(name, state="running", status="Up 1 hour", **labels):
    return {"Names": [f"/{name}"], "State": state, "Status": status, "Labels": labels}


def test_containers_stopped_and_unhealthy():
    listing = [
        box("hex703-redis-1", "exited", "Exited (137) 1 min ago"),
        box("hex703-opencti-1", status="Up 2 hours (unhealthy)"),
        box("hex703-worker-1"),
    ]
    assert en(containers(listing)) == {
        "container:hex703-redis-1": "container hex703-redis-1 is exited (Exited (137) 1 min ago)",
        "container:hex703-opencti-1": "container hex703-opencti-1 is unhealthy",
    }


def test_an_add_on_that_completes_no_pass_has_its_own_text():
    listing = [
        box("hex703-connector-telegram-1", status="Up 2 hours (unhealthy)",
            **{"hex703.heartbeat": "on"}),
        box("hex703-connector-nvd-kev-1", status="Up 2 hours (healthy)",
            **{"hex703.heartbeat": "on"}),
    ]  # fmt: skip
    assert en(containers(listing)) == {
        "container:hex703-connector-telegram-1": "hex703-connector-telegram-1 runs but has not "
        "completed its work in time; see its log",
    }


def test_containers_skip_compose_run_jobs_and_one_shot_checks():
    listing = [
        box("hex703-reporting-run-1", "exited", **{"com.docker.compose.oneoff": "True"}),
        box("hex703-secrets-check-1", "exited", **{"hex703.monitor": "off"}),
    ]
    assert containers(listing) == {}


def test_connectors_inactive_and_queue_backlog():
    nodes = [
        {"name": "CVE", "active": False, "built_in": False, "connector_queue_details": None},
        {"name": "[FEED - RSS] x", "active": False, "built_in": True},  # no heartbeat: skipped
        {"name": "KEV", "active": True, "built_in": False,
         "connector_queue_details": {"messages_number": 501}},
    ]  # fmt: skip
    assert en(connectors(nodes, 500)) == {
        "connector:CVE": "connector CVE is not active",
        "queue:KEV": "queue of KEV holds 501 messages",
    }


def test_elastic_red_and_disk_full():
    fs = {"nodes": {"n": {"fs": {"total": {"total_in_bytes": 100, "available_in_bytes": 10}}}}}
    assert elastic({"status": "yellow"}, fs, 90) == {}
    assert en(elastic({"status": "red"}, fs, 85)) == {
        "elastic:status": "Elasticsearch cluster status is red",
        "elastic:disk": "Elasticsearch data disk is 90% full",
    }


def test_tracker_alerts_after_n_checks_once_and_reports_recovery():
    t = Tracker(2)
    down = {"container:x": "container x is exited"}
    assert t.update(down) == ([], [])  # a restart is not an alert
    assert t.update(down) == (["container x is exited"], [])
    assert t.update(down) == ([], [])  # once
    assert t.update({}) == ([], ["container:x"])
    assert t.update({}) == ([], [])
    assert t.update(down) == ([], [])  # counting starts again
    t2 = Tracker(2)
    t2.update(down)
    assert t2.update({}) == ([], [])  # cleared before alerting: nothing to recover


def test_stack_severity():
    from service_alerting.health import severity

    assert severity("opencti") == severity("elastic:disk") == "critical"
    assert severity("container:hex703-elasticsearch-1") == "critical"
    assert severity("container:hex703-connector-epss-1") == severity("queue:CVE") == "high"


def test_tracker_keeps_what_could_not_be_checked():
    t = Tracker(2)
    down = {"container:x": "container x is exited"}
    t.update(down)
    t.update(down)  # alerted
    unreachable = {"docker": "cannot list containers"}
    assert t.update(unreachable, {"container:"}) == ([], [])  # not "recovered"
    assert t.update(unreachable, {"container:"}) == (["cannot list containers"], [])
    assert t.update({}) == ([], ["container:x", "docker"])  # checked again: both cleared
    t3 = Tracker(3)
    t3.update(down)
    t3.update(unreachable, {"container:"})  # an unchecked round does not count either way
    assert t3.update(down) == ([], [])
    assert t3.update(down) == (["container x is exited"], [])


class Resp:
    def __init__(self, data, status=200):
        self.data, self.status = data, status

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    def json(self):
        return self.data


class Session:
    def __init__(self, fail=(), status=200):
        self.fail, self.calls, self.status = fail, [], status

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if any(f in url for f in self.fail):
            raise ConnectionError("refused")
        if "containers" in url:
            return Resp([])
        return Resp({"error": "x"} if self.status >= 400 else {"status": "green"}, self.status)


class Api:
    def __init__(self, fail=False):
        self.fail = fail

    def query(self, q):
        if self.fail:
            raise RuntimeError("502")
        return {"data": {"connectors": []}}


CFG = {"queue_max": 500, "disk_max": 85}


def test_check_filters_on_the_project_and_reports_unreachable_parts():
    s = Session()
    assert check(Api(), s, "http://d:2375", "http://es:9200", "hex703", CFG)[:2] == ({}, set())
    project = '{"label": ["com.docker.compose.project=hex703"]}'
    assert s.calls[0] == ("http://d:2375/containers/json", {"all": 1, "filters": project})
    problems, unknown, seen = check(Api(fail=True), Session(fail=["d:2375", "es:9200"]),
                              "http://d:2375", "http://es:9200", "hex703", CFG)  # fmt: skip
    assert set(problems) == {"docker", "opencti", "elastic"}
    assert unknown == {"container:", "connector:", "queue:", "run:", "elastic:"}
    assert seen == {"containers": None, "connectors": None, "disk": None}  # unknown, not empty


NOW = datetime(2026, 12, 5, 14, 0, tzinfo=UTC).timestamp()


def node(name, queued=0):
    return {"name": name, "active": True, "built_in": False,
            "connector_queue_details": {"messages_number": queued}}  # fmt: skip


def run(name, started):
    return {"timestamp": started, "connector": {"name": name}}


def test_a_run_in_progress_too_long_with_nothing_queued_is_stuck():  # #307
    nodes = [node("MITRE ATT&CK"), node("NIST NVD CVE", queued=900), node("KEV")]
    works = [run("MITRE ATT&CK", "2026-12-05T01:44:05.548Z"),  # 12 h 16 min, empty queue: stuck
             run("MITRE ATT&CK", "2026-12-05T13:00:00Z"),  # a newer one does not hide it
             run("NIST NVD CVE", "2026-12-04T10:00:00Z"),  # long, but its queue is working
             run("KEV", "2026-12-05T08:00:00Z"),  # 6 h: within the limit
             run("Gone", "2026-12-01T00:00:00Z"),  # no such connector now
             {"timestamp": "not a time", "connector": {"name": "KEV"}},
             {"connector": None}]  # fmt: skip
    assert stuck_runs(works, nodes, 12, NOW) == {
        "run:MITRE ATT&CK": ("health.run.stuck", {"name": "MITRE ATT&CK", "hours": 12})
    }
    assert stuck_runs(works, nodes, 13, NOW) == {}


def test_runs_that_cannot_be_read_are_unknown_not_an_opencti_outage(monkeypatch):  # #307
    class Runs(Api):
        def __init__(self, works):
            super().__init__()
            self.works = works

        def query(self, q, variables=None):
            if "works" not in q:
                return {"data": {"connectors": [node("MITRE ATT&CK")]}}
            if self.works is None:
                raise RuntimeError("403")
            return {"data": {"works": {"edges": [{"node": w} for w in self.works]}}}

    monkeypatch.setattr(health.time, "time", lambda: NOW)
    cfg = CFG | {"run_max_hours": 12}
    problems, unknown, _ = check(Runs(None), Session(), "http://d", "http://es", "hex703", cfg)
    assert "opencti" not in problems and unknown == {"run:"}
    old = [run("MITRE ATT&CK", "2026-12-04T00:00:00Z")]
    problems, unknown, _ = check(Runs(old), Session(), "http://d", "http://es", "hex703", cfg)
    assert set(problems) == {"run:MITRE ATT&CK"} and unknown == set()
    problems, _, _ = check(Runs(old), Session(), "http://d", "http://es", "hex703", CFG)
    assert problems == {}  # 0 or unset: not watched
    assert health.vitals.is_bad("connectors", {"run:MITRE ATT&CK"})  # the Health tab's group


def test_check_an_elasticsearch_error_reply_is_not_healthy():
    problems, _, _ = check(Api(), Session(status=503), "http://d", "http://es", "hex703", CFG)
    assert set(problems) == {"elastic"}


def test_main_starts_even_when_opencti_is_down(monkeypatch, tmp_path):
    monkeypatch.setenv("ALERT_CODES_FILE", str(tmp_path / "codes.json"))
    from service_alerting import health

    made = {}

    class Client:
        def __init__(self, *a, **kw):
            made.update(kw)

    class Stop(Exception):
        pass

    def stop(_):
        raise Stop

    monkeypatch.setattr(health.pycti, "OpenCTIApiClient", Client)
    monkeypatch.setattr(
        health, "check", lambda *a: ({}, set(), {"containers": [], "connectors": [], "disk": None})
    )
    monkeypatch.setattr(health.time, "sleep", stop)
    monkeypatch.setattr(health.send, "outbox", lambda known: health.send.Outbox({}, 20, "en"))
    monkeypatch.setattr(health.settings, "secret", lambda name: "token")
    monkeypatch.setenv("MONITOR_OUTBOX_FILE", str(tmp_path / "none" / "outbox.json"))
    for k, v in {"MONITOR_CHANNELS": "owner", "MONITOR_QUEUE_MAX": "1", "OPENCTI_URL": "http://o",
                 "MONITOR_DISK_MAX_PERCENT": "85", "MONITOR_INTERVAL_SECONDS": "60",
                 "MONITOR_FAILS_BEFORE_ALERT": "3", "MONITOR_DOCKER_URL": "http://d",
                 "MONITOR_ES_URL": "http://es", "MONITOR_PROJECT": "hex703"}.items():  # fmt: skip
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("MONITOR_HEALTH_FILE", str(tmp_path / "health.json"))
    try:
        health.main()
    except Stop:
        pass
    assert made["perform_health_check"] is False


def test_snapshot_gives_codes_once_alerted_and_start_times(tmp_path):
    from service_alerting.health import save, snapshot

    t = Tracker(2)
    t.update({"connector:CVE": ("health.connector.inactive", {"name": "CVE"}),
              "elastic:disk": ("health.elastic.disk", {"used": "90"})})  # fmt: skip
    told = {"elastic:disk": (t.last["elastic:disk"], "C-S4")}
    snap = snapshot(t, told, {"elastic:disk": 100.0}, [], 160.0, 60)
    assert snap["checked"] == 160.0 and snap["interval"] == 60
    assert [(p["key"], p["code"], p["severity"], p["since"]) for p in snap["problems"]] == [
        ("connector:CVE", None, "high", 160.0),  # seen, not alerted yet
        ("elastic:disk", "C-S4", "critical", 100.0),
    ]
    assert snap["problems"][0]["text"] == "health.connector.inactive"
    path = tmp_path / "health.json"
    save(path, snap)
    assert json.loads(path.read_text()) == snap and not path.with_suffix(".tmp").exists()


def fs(*used):
    nodes = {str(i): {"fs": {"total": {"available_in_bytes": 100 - u, "total_in_bytes": 100}}}
             for i, u in enumerate(used)}  # fmt: skip
    return {"nodes": nodes}


def test_what_is_watched_is_listed_in_order():
    listing = [
        box("hex703-worker-1"),
        box("hex703-opencti-1", status="Up 2 hours (healthy)"),
        box("hex703-reporting-run-1", "exited", **{"com.docker.compose.oneoff": "True"}),
    ]
    nodes = [
        {"name": "kev", "active": True, "built_in": False, "connector_queue_details": None},
        {"name": "CVE", "active": False, "built_in": True,
         "connector_queue_details": {"messages_number": 7}},
    ]  # fmt: skip
    assert listed_containers(listing) == [
        {"name": "hex703-opencti-1", "state": "running", "status": "Up 2 hours (healthy)"},
        {"name": "hex703-worker-1", "state": "running", "status": "Up 1 hour"},
    ]
    assert listed_connectors(nodes) == [
        {"name": "CVE", "active": False, "built_in": True, "queue": 7},
        {"name": "kev", "active": True, "built_in": False, "queue": 0},
    ]


def test_an_odd_reply_is_a_part_not_reached_and_never_stops_the_monitor():
    for node in (
        {"name": None, "active": True, "built_in": False},
        {"name": "x", "built_in": True},
    ):

        class Odd(Api):
            def query(self, q):
                return {"data": {"connectors": [node]}}  # noqa: B023

        problems, unknown, seen = check(Odd(), Session(), "http://d", "http://e", "hex703", CFG)
        assert set(problems) == {"opencti"} and unknown == {"connector:", "queue:", "run:"}
        assert seen["connectors"] is None and seen["containers"] == []


def test_the_fullest_disk_is_the_one_that_alerts():
    assert en(elastic({}, fs(90, 40), 85)) == {
        "elastic:disk": "Elasticsearch data disk is 90% full"
    }


def test_the_history_keeps_a_day_of_points_with_gaps_for_what_was_not_read():
    history = []
    seen = {"connectors": [{"queue": 2}, {"queue": 3}], "disk": 41.5, "waiting": 4,
            "host": {"cpu": 10.0, "mem": 50.0}}  # fmt: skip
    for i in range(200):  # checks every 2 minutes: every third is a point
        history = sample(history, seen, 1000.0 + i * 120)
    assert len(history) == 67
    assert history[0] == {"at": 1000.0, "queue": 5, "disk": 41.5, "cpu": 10.0, "mem": 50.0,
                          "waiting": 4}  # fmt: skip
    for i in range(400):
        history = sample(history, {"connectors": None, "disk": None}, 1e6 + i * 300)
    assert len(history) == 288
    assert history[-1] == {"at": 1e6 + 399 * 300, "queue": None, "disk": None, "cpu": None,
                           "mem": None, "waiting": None}  # fmt: skip
    assert sample(history, seen, 5.0)[-1]["at"] == 5.0  # a clock set back still gets points


POINT = {"at": 5.0, "queue": None, "disk": 3.0, "cpu": None, "mem": 1.0, "waiting": 0.0}


def test_a_restart_keeps_the_history(tmp_path):
    path = tmp_path / "health.json"
    assert load_history(path) == []
    old = {"at": 4.0, "queue": 1, "disk": 2}  # written before #250
    odd = {"at": 6.0, "queue": "x", "disk": True, "cpu": 10**400, "mem": float("nan")}
    path.write_text(json.dumps({"history": [old, POINT, odd, {"at": "x"}]}))
    none = dict.fromkeys(POINT)
    assert load_history(path) == [none | {"at": 4.0, "queue": 1.0, "disk": 2.0}, POINT,
                                  none | {"at": 6.0}]  # fmt: skip
    for broken in ("{", "{}", '{"history": [1]}', '{"history": 5}', "[]", "null"):
        path.write_text(broken)
        assert load_history(path) == []


def test_the_health_file_carries_parts_history_and_the_week(monkeypatch, tmp_path):
    (tmp_path / "backup.json").write_text('{"at": 1.0, "bytes": 5, "seconds": 2, "kept": 7}')
    test_main_starts_even_when_opencti_is_down(monkeypatch, tmp_path)
    state = json.loads((tmp_path / "health.json").read_text())
    assert state["parts"]["containers"] == [] and state["parts"]["backup_max"] == 26
    assert state["parts"]["backup"] == {"at": 1.0, "bytes": 5.0, "seconds": 2.0, "kept": 7.0}
    assert state["parts"]["waiting"] is None  # no outbox folder here
    assert state["parts"]["host"]["mem_total"] > 0
    assert len(state["history"]) == 1 and state["hours"][0]["bad"] == []
    assert [p["key"] for p in state["problems"]] == ["backup"]


def test_check_gives_what_each_part_answered():
    class Full(Session):
        def get(self, url, params=None, timeout=None):
            if "containers" in url:
                return Resp([box("hex703-redis-1")])
            return Resp(fs(40) | {"status": "green"})

    class One(Api):
        def query(self, q):
            node = {"name": "CVE", "active": True, "built_in": False}
            return {"data": {"connectors": [node]}}

    problems, unknown, seen = check(One(), Full(), "http://d", "http://es", "hex703", CFG)
    assert problems == {} and unknown == set() and seen["disk"] == 40.0
    assert seen["containers"][0]["name"] == "hex703-redis-1"
    assert seen["connectors"][0] == {"name": "CVE", "active": True, "built_in": False, "queue": 0}


def test_main_gives_check_the_usage_reader_and_watches_the_configured_backup_hours(
    monkeypatch, tmp_path
):  # #280: a main that drops either one fails here
    from service_alerting import health

    usage, hours = [], []

    def check(*a):
        usage.append(a[6] if len(a) > 6 else None)
        return {}, set(), {"containers": [], "connectors": [], "disk": None}

    def backup_problem(last, max_hours, now, running):
        hours.append(max_hours)
        return {}

    monkeypatch.setenv("MONITOR_BACKUP_MAX_HOURS", "5")
    test_main_starts_even_when_opencti_is_down(monkeypatch, tmp_path)  # one round, then stops
    monkeypatch.setattr(health, "check", check)
    monkeypatch.setattr(health.vitals, "backup_problem", backup_problem)
    try:
        health.main()
    except Exception as e:  # the Stop of the harness above
        assert type(e).__name__ == "Stop"
    assert len(usage) == 1 and isinstance(usage[0], health.vitals.Usage)
    assert hours == [5]
    assert json.loads((tmp_path / "health.json").read_text())["parts"]["backup_max"] == 5


def test_main_goes_on_with_the_kept_history(monkeypatch, tmp_path):
    (tmp_path / "health.json").write_text(json.dumps({"history": [POINT]}))
    test_main_starts_even_when_opencti_is_down(monkeypatch, tmp_path)
    history = json.loads((tmp_path / "health.json").read_text())["history"]
    assert history[0] == POINT and len(history) == 2


def test_check_adds_cpu_and_memory_and_goes_on_without_them():
    class Full(Session):
        refuse = False

        def get(self, url, params=None, timeout=None):
            if url.endswith("/stats?stream=false&one-shot=true"):
                if self.refuse:
                    raise ConnectionError("403")
                assert params is None  # the proxy wants this query exactly
                cpu = {"cpu_usage": {"total_usage": 5}, "system_cpu_usage": 50}
                mem = {"usage": 100, "stats": {"inactive_file": 30}}
                return Resp({"cpu_stats": cpu, "memory_stats": mem})
            if "containers" in url:
                return Resp([box("hex703-redis-1") | {"Id": "a" * 64}])
            return super().get(url, params, timeout)

    s = Full()
    args = (Api(), s, "http://d", "http://es", "hex703", CFG, vitals.Usage())
    problems, _, seen = check(*args)
    assert problems == {} and seen["containers"][0]["mem"] == 70
    s.refuse = True
    problems, _, seen = check(*args)
    assert problems == {} and "mem" not in seen["containers"][0]


def test_stuck_alerts_open_a_problem_that_stays_while_the_outbox_cannot_be_read(
    monkeypatch, tmp_path
):
    from service_alerting import health

    outbox = tmp_path / "outbox.json"
    outbox.write_text(json.dumps([{"dest": ["telegram", "-1"], "items": [["secret", "l"]]}]))
    kept = {"at": 1_799_996_400.0, "bad": ["disk"]}
    (tmp_path / "health.json").write_text(json.dumps({"hours": [kept]}))
    told, rounds = [], []

    class Stop(Exception):
        pass

    def sleep(_):
        rounds.append(json.loads((tmp_path / "health.json").read_text()))
        if len(rounds) == 2:
            raise Stop
        outbox.write_text("{")

    monkeypatch.setattr(health.vitals, "STUCK_SECONDS", 0)
    monkeypatch.setattr(health.time, "time", lambda: 1_800_000_100.0)
    monkeypatch.setattr(health, "tell", lambda *a: told.append((a[3], a[-1])))
    monkeypatch.setattr(health, "check", lambda *a: ({}, set(), {
        "containers": [], "connectors": [], "disk": None}))  # fmt: skip
    monkeypatch.setattr(health.pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(health.settings, "secret", lambda name: "token")
    monkeypatch.setattr(health.send, "outbox", lambda known: health.send.Outbox({}, 20, "en"))
    monkeypatch.setattr(health.time, "sleep", sleep)
    for k, v in {"MONITOR_CHANNELS": "", "MONITOR_QUEUE_MAX": "1", "OPENCTI_URL": "http://o",
                 "MONITOR_DISK_MAX_PERCENT": "85", "MONITOR_INTERVAL_SECONDS": "60",
                 "MONITOR_FAILS_BEFORE_ALERT": "1", "MONITOR_DOCKER_URL": "http://d",
                 "MONITOR_ES_URL": "http://es", "MONITOR_PROJECT": "hex703",
                 "MONITOR_OUTBOX_FILE": str(outbox), "MONITOR_HEALTH_FILE":
                 str(tmp_path / "health.json"), "ALERT_CODES_FILE": str(tmp_path / "c.json"),
                 }.items():  # fmt: skip
        monkeypatch.setenv(k, v)
    try:
        health.main()
    except Stop:
        pass
    assert told == [("outbox", "alert.stack")]  # and no recovery while it cannot be read
    assert [[p["key"] for p in r["problems"]] for r in rounds] == [["outbox"], ["outbox"]]
    assert [r["parts"]["waiting"] for r in rounds] == [1, None]
    assert rounds[0]["hours"][0] == kept and rounds[0]["hours"][-1]["bad"] == ["alerts"]
    assert "secret" not in json.dumps(rounds)
