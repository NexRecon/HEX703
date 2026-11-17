from service_alerting.health import Tracker, check, connectors, containers, elastic


def box(name, state="running", status="Up 1 hour", **labels):
    return {"Names": [f"/{name}"], "State": state, "Status": status, "Labels": labels}


def test_containers_stopped_unhealthy_and_gone():
    seen = set()
    assert containers([box("hex703-redis-1"), box("hex703-worker-1")], seen) == {}
    listing = [box("hex703-redis-1", "exited", "Exited (137) 1 min ago"),
               box("hex703-opencti-1", status="Up 2 hours (unhealthy)")]  # fmt: skip
    assert containers(listing, seen) == {
        "container:hex703-redis-1": "container hex703-redis-1 is exited (Exited (137) 1 min ago)",
        "container:hex703-opencti-1": "container hex703-opencti-1 is unhealthy",
        "container:hex703-worker-1": "container hex703-worker-1 is gone",
    }


def test_containers_skip_compose_run_jobs_and_one_shot_checks():
    listing = [
        box("hex703-reporting-run-1", "exited", **{"com.docker.compose.oneoff": "True"}),
        box("hex703-secrets-check-1", "exited", **{"hex703.monitor": "off"}),
    ]
    assert containers(listing, set()) == {}


def test_connectors_inactive_and_queue_backlog():
    nodes = [
        {"name": "CVE", "active": False, "built_in": False, "connector_queue_details": None},
        {"name": "[FEED - RSS] x", "active": False, "built_in": True},  # no heartbeat: skipped
        {"name": "KEV", "active": True, "built_in": False,
         "connector_queue_details": {"messages_number": 501}},
    ]  # fmt: skip
    assert connectors(nodes, 500) == {
        "connector:CVE": "connector CVE is not active",
        "queue:KEV": "queue of KEV holds 501 messages",
    }


def test_elastic_red_and_disk_full():
    fs = {"nodes": {"n": {"fs": {"total": {"total_in_bytes": 100, "available_in_bytes": 10}}}}}
    assert elastic({"status": "yellow"}, fs, 90) == {}
    assert elastic({"status": "red"}, fs, 85) == {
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


class Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class Session:
    def __init__(self, fail=()):
        self.fail, self.calls = fail, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if any(f in url for f in self.fail):
            raise ConnectionError("refused")
        return Resp([] if "containers" in url else {"status": "green", "nodes": {}})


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
    assert check(Api(), s, "http://d:2375", "http://es:9200", "hex703", set(), CFG) == {}
    project = '{"label": ["com.docker.compose.project=hex703"]}'
    assert s.calls[0] == ("http://d:2375/containers/json", {"all": 1, "filters": project})
    problems = check(Api(fail=True), Session(fail=["d:2375", "es:9200"]), "http://d:2375",
                     "http://es:9200", "hex703", set(), CFG)  # fmt: skip
    assert set(problems) == {"docker", "opencti", "elastic"}
