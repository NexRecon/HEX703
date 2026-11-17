"""Watch the stack itself and alert when something breaks (#21). Setup: README.md.

Every MONITOR_INTERVAL_SECONDS it looks at:
- containers of the compose project, through a Docker API proxy that answers the container
  list only: one that is not running (a stopped container stays listed as exited) or unhealthy;
- OpenCTI's API: not answering, a (non built-in) connector no longer active, or a connector
  queue holding more than MONITOR_QUEUE_MAX messages;
- Elasticsearch: cluster status red, or its data disk more than MONITOR_DISK_MAX_PERCENT full.

A problem is alerted once it has been seen MONITOR_FAILS_BEFORE_ALERT checks in a row (a
restart is not an alert), and once only; when it clears, that is logged too. While a part
(Docker, OpenCTI, Elasticsearch) cannot be reached, that is the problem, and what was wrong
inside it is kept, not reported as recovered. Alerts go to the channels named in
MONITOR_CHANNELS (deploy/alert-channels.env), through send.Outbox (#17), and logged.

OPENCTI_TOKEN_FILE=... uv run python -m service_alerting.health
"""

import json
import logging
import time

import pycti
import requests

from hex_common import settings
from hex_common.i18n import t
from service_alerting import channels, send

log = logging.getLogger("service_alerting.health")


def say(problem: tuple, lang: str = "en") -> str:
    """A problem is (locale key, values), so the log is English and alerts use ALERT_LANG."""
    key, values = problem
    return t(key, lang, **values)


_CONNECTORS = """query Monitor {
  connectors { name active built_in connector_queue_details { messages_number } }
}"""


def containers(listing: list[dict]) -> dict[str, tuple]:
    """Docker's container list -> problems."""
    problems = {}
    for c in listing:
        labels = c.get("Labels") or {}
        if (
            labels.get("com.docker.compose.oneoff") == "True"
            or labels.get("hex703.monitor") == "off"
        ):
            continue  # `compose run` jobs (reports) and one-shot checks end by design
        name = c["Names"][0].lstrip("/")
        if c["State"] != "running":
            problems[f"container:{name}"] = ("health.container.state",
                                             {"name": name, "state": c["State"],
                                              "status": c["Status"]})  # fmt: skip
        elif "(unhealthy)" in c["Status"]:
            problems[f"container:{name}"] = ("health.container.unhealthy", {"name": name})
    return problems


def connectors(nodes: list[dict], queue_max: int) -> dict[str, tuple]:
    problems = {}
    for n in nodes:
        name = n["name"]
        if not n["built_in"] and not n["active"]:  # built-ins (feeds, tasks) have no heartbeat
            problems[f"connector:{name}"] = ("health.connector.inactive", {"name": name})
        queued = (n.get("connector_queue_details") or {}).get("messages_number") or 0
        if queued > queue_max:
            problems[f"queue:{name}"] = ("health.queue", {"name": name, "n": queued})
    return problems


def elastic(health: dict, fs: dict, disk_max: int) -> dict[str, tuple]:
    problems = {}
    if health.get("status") == "red":
        problems["elastic:status"] = ("health.elastic.red", {})
    for node in fs.get("nodes", {}).values():
        total = node["fs"]["total"]
        used = 100 * (1 - total["available_in_bytes"] / total["total_in_bytes"])
        if used > disk_max:
            problems["elastic:disk"] = ("health.elastic.disk", {"used": f"{used:.0f}"})
    return problems


class Tracker:
    """Turns each check's problems into alerts: after `fails` checks in a row, and once."""

    def __init__(self, fails: int):
        self.fails, self.count, self.alerted, self.last = fails, {}, set(), {}

    def update(self, problems: dict[str, tuple], unknown=()) -> tuple[list[tuple], list[str]]:
        """-> (messages to alert now, keys that recovered). Keys starting with a prefix in
        `unknown` could not be checked this round: they stay as they were."""
        held = {k: v for k, v in self.last.items() if unknown and k.startswith(tuple(unknown))}
        problems = self.last = held | problems
        self.count = {k: self.count.get(k, 0) + (k not in held) for k in problems}
        new = [k for k, n in self.count.items() if n >= self.fails and k not in self.alerted]
        recovered = sorted(self.alerted - problems.keys())
        self.alerted = (self.alerted | set(new)) - set(recovered)
        return [problems[k] for k in sorted(new)], recovered


def check(api, session, docker_url: str, es_url: str, project: str, cfg) -> tuple[dict, set]:
    """One round of every check -> (problems, prefixes of the keys that could not be checked).
    A part that cannot be reached is itself a problem."""
    problems, unknown = {}, set()

    def get(url, **params):
        r = session.get(url, params=params or None, timeout=10)
        r.raise_for_status()  # an error body must not pass for a healthy reply
        return r.json()

    try:
        flt = json.dumps({"label": [f"com.docker.compose.project={project}"]})
        problems |= containers(get(f"{docker_url}/containers/json", all=1, filters=flt))
    except Exception as e:
        problems["docker"] = ("health.docker.down", {"error": f"{type(e).__name__}: {e}"})
        unknown.add("container:")
    try:
        problems |= connectors(api.query(_CONNECTORS)["data"]["connectors"], cfg["queue_max"])
    except Exception as e:
        problems["opencti"] = ("health.opencti.down", {"error": f"{type(e).__name__}: {e}"})
        unknown |= {"connector:", "queue:"}
    try:
        health = get(f"{es_url}/_cluster/health")
        problems |= elastic(health, get(f"{es_url}/_nodes/stats/fs"), cfg["disk_max"])
    except Exception as e:
        problems["elastic"] = ("health.elastic.down", {"error": f"{type(e).__name__}: {e}"})
        unknown.add("elastic:")
    return problems, unknown


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("api", "worker"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    known = channels.read()
    names = [n.strip().lower() for n in settings.get("MONITOR_CHANNELS").split(",") if n.strip()]
    for n in names:
        if n not in known:
            log.warning("MONITOR_CHANNELS names %s, but there is no ALERT_CHANNEL_%s", n, n.upper())
    dests = {n: known[n] for n in names if n in known}
    cfg = {"queue_max": settings.get_int("MONITOR_QUEUE_MAX"),
           "disk_max": settings.get_int("MONITOR_DISK_MAX_PERCENT")}  # fmt: skip
    interval = settings.get_int("MONITOR_INTERVAL_SECONDS")
    tracker = Tracker(settings.get_int("MONITOR_FAILS_BEFORE_ALERT"))
    api = pycti.OpenCTIApiClient(  # no check at start: an OpenCTI that is down must be reported
        settings.get("OPENCTI_URL"), settings.secret("OPENCTI_TOKEN"), log_level="error",
        perform_health_check=False,
    )  # fmt: skip
    docker_url, es_url = settings.get("MONITOR_DOCKER_URL"), settings.get("MONITOR_ES_URL")
    project, session = settings.get("MONITOR_PROJECT"), requests.Session()
    box, told = send.outbox(known), {}  # told: key -> the problem alerted, for its recovery
    log.info("watching project %s every %d s -> %s", project, interval, dests or "no destination")
    while True:
        alerts, recovered = tracker.update(*check(api, session, docker_url, es_url, project, cfg))
        told |= {k: v for k, v in tracker.last.items() if v in alerts}
        for problem in alerts:
            log.warning("HEALTH ALERT %s -> %s", say(problem), dests or "no destination")
            text = t("alert.health", box.lang, problem=say(problem, box.lang))
            box.put(dests, text, text)
        for key in recovered:
            log.info("HEALTH OK %s recovered", key)
            problem = told.pop(key, None)
            text = t(
                "alert.health.ok", box.lang, problem=say(problem, box.lang) if problem else key
            )
            box.put(dests, text, text)
        time.sleep(interval)


if __name__ == "__main__":
    main()
