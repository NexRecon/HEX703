"""Watch the stack itself and alert when something breaks (#21). Setup: README.md.

Every MONITOR_INTERVAL_SECONDS it looks at:
- containers of the compose project, through a Docker API proxy that answers the container
  list and each one's CPU and memory, nothing else: one that is not running (a stopped
  container stays listed as exited) or unhealthy;
- OpenCTI's API: not answering, a (non built-in) connector no longer active, or a connector
  queue holding more than MONITOR_QUEUE_MAX messages;
- Elasticsearch: cluster status red, or its data disk more than MONITOR_DISK_MAX_PERCENT full;
- the newest backup older than MONITOR_BACKUP_MAX_HOURS, and alerts that stay unsent (#250).

A problem is alerted once it has been seen MONITOR_FAILS_BEFORE_ALERT checks in a row (a
restart is not an alert), and once only; when it clears, that is logged too. While a part
(Docker, OpenCTI, Elasticsearch) cannot be reached, that is the problem, and what was wrong
inside it is kept, not reported as recovered. Alerts go to the channels named in
MONITOR_CHANNELS (deploy/alert-channels.env), through send.Outbox (#17), and logged.
After each round the current state is written to MONITOR_HEALTH_FILE, which the settings page
shows in its Health tab (#116).

OPENCTI_TOKEN_FILE=... uv run python -m service_alerting.health
"""

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

import pycti
import requests

from hex_common import settings
from hex_common.i18n import t
from service_alerting import channels, record, send, vitals

log = logging.getLogger("service_alerting.health")


def say(problem: tuple, lang: str = "en") -> str:
    """A problem is (locale key, values), so the log is English and alerts use ALERT_LANG."""
    key, values = problem
    return t(key, lang, **values)


_CONNECTORS = """query Monitor {
  connectors { name active built_in connector_queue_details { messages_number } }
}"""
_RUNS = """query MonitorRuns($f: FilterGroup) {
  works(first: 500, orderBy: timestamp, orderMode: asc, filters: $f) {
    edges { node { timestamp connector { name } } }
  }
}"""  # runs (works) not finished: an official connector can hang in one (#307)
_RUNNING = {"mode": "and", "filterGroups": [],
            "filters": [{"key": "status", "values": ["wait", "progress"]}]}  # fmt: skip


def watched(listing: list[dict]) -> list[dict]:
    """Without `compose run` jobs (reports) and one-shot checks, which end by design."""
    out = []
    for c in listing:
        labels = c.get("Labels") or {}
        if (
            labels.get("com.docker.compose.oneoff") != "True"
            and labels.get("hex703.monitor") != "off"
        ):
            out.append(c)
    return out


def containers(listing: list[dict]) -> dict[str, tuple]:
    """Docker's container list -> problems."""
    problems = {}
    for c in watched(listing):
        labels = c.get("Labels") or {}
        name = c["Names"][0].lstrip("/")
        if c["State"] != "running":
            problems[f"container:{name}"] = ("health.container.state",
                                             {"name": name, "state": c["State"],
                                              "status": c["Status"]})  # fmt: skip
        elif "(unhealthy)" in c["Status"]:  # an add-on's own check: hex_common.heartbeat (#242)
            why = "overdue" if "hex703.heartbeat" in labels else "unhealthy"
            problems[f"container:{name}"] = (f"health.container.{why}", {"name": name})
    return problems


def in_queue(node: dict) -> int:
    return (node.get("connector_queue_details") or {}).get("messages_number") or 0


def connectors(nodes: list[dict], queue_max: int) -> dict[str, tuple]:
    problems = {}
    for n in nodes:
        name = n["name"]
        if not n["built_in"] and not n["active"]:  # built-ins (feeds, tasks) have no heartbeat
            problems[f"connector:{name}"] = ("health.connector.inactive", {"name": name})
        queued = in_queue(n)
        if queued > queue_max:
            problems[f"queue:{name}"] = ("health.queue", {"name": name, "n": queued})
    return problems


def stuck_runs(works: list[dict], nodes: list[dict], max_hours: int, now: float) -> dict:
    """A run in progress longer than `max_hours` while its connector has nothing queued: it is
    waiting on something that will not come (MITRE's download has no time limit, #307)."""
    queued = {n["name"]: in_queue(n) for n in nodes}
    oldest: dict[str, float] = {}
    for w in works:
        name = (w.get("connector") or {}).get("name")
        try:
            started = datetime.fromisoformat(w["timestamp"]).timestamp()
        except (KeyError, TypeError, ValueError):
            continue
        if name and queued.get(name) == 0:
            oldest[name] = min(started, oldest.get(name, started))
    return {f"run:{name}": ("health.run.stuck", {"name": name, "hours": int((now - t) // 3600)})
            for name, t in oldest.items() if now - t > max_hours * 3600}  # fmt: skip


def disk_used(fs: dict) -> float | None:
    """Percent used of the fullest data disk; None when no node is listed."""
    totals = [node["fs"]["total"] for node in fs.get("nodes", {}).values()]
    return max((100 * (1 - d["available_in_bytes"] / d["total_in_bytes"]) for d in totals),
               default=None)  # fmt: skip


def elastic(health: dict, fs: dict, disk_max: int) -> dict[str, tuple]:
    problems = {}
    if health.get("status") == "red":
        problems["elastic:status"] = ("health.elastic.red", {})
    used = disk_used(fs)
    if used is not None and used > disk_max:
        problems["elastic:disk"] = ("health.elastic.disk", {"used": f"{used:.0f}"})
    return problems


def listed_containers(listing: list[dict]) -> list[dict]:
    """What the Health tab lists (#185)."""
    return sorted(({"name": c["Names"][0].lstrip("/"), "state": c["State"], "status": c["Status"]}
                   for c in watched(listing)), key=lambda c: c["name"])  # fmt: skip


def listed_connectors(nodes: list[dict]) -> list[dict]:
    return sorted(({"name": n["name"], "active": bool(n["active"]),
                    "built_in": bool(n["built_in"]), "queue": in_queue(n)} for n in nodes),
                  key=lambda n: n["name"].lower())  # fmt: skip


SAMPLE_SECONDS = 300  # one point of the Health tab's history ...
SAMPLES = 288  # ... and a day of them
POINT = ("at", "queue", "disk", "cpu", "mem", "waiting")


def sample(history: list, seen: dict, now: float) -> list:
    """The history with a point for now added when the last one is old enough. A part that could
    not be read is None: a gap, not a zero."""
    if history and 0 <= now - history[-1]["at"] < SAMPLE_SECONDS:
        return history
    nodes = seen["connectors"]
    queue = None if nodes is None else sum(n["queue"] for n in nodes)
    host = seen.get("host") or {}
    point = {"at": now, "queue": queue, "disk": seen["disk"], "cpu": host.get("cpu"),
             "mem": host.get("mem"), "waiting": seen.get("waiting")}  # fmt: skip
    return [*history, point][-SAMPLES:]


def load(path: Path):
    """The health file as it was, None when there is no usable one."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def load_history(path: Path) -> list:
    """The points kept in the health file, so a restart does not empty the history."""
    try:
        points = [{k: vitals.finite(p.get(k)) for k in POINT} for p in load(path)["history"]]
    except (KeyError, TypeError, AttributeError):
        return []
    return [p for p in points if p["at"] is not None]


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


RECENT = 10  # recoveries kept in the health file


def snapshot(tracker: Tracker, told: dict, since: dict, recent: list, now: float,
             interval: int) -> dict:  # fmt: skip
    """The state the Health tab shows: open problems (with their code once alerted), the last
    recoveries, and when this was checked. Texts stay locale keys, shown in the reader's
    language."""
    problems = [{"key": k, "text": p[0], "values": p[1], "severity": severity(k),
                 "code": told[k][1] if k in told else None, "since": since.get(k, now)}
                for k, p in sorted(tracker.last.items())]  # fmt: skip
    return {"checked": now, "interval": interval, "problems": problems, "recovered": recent}


def save(path: Path, data: dict) -> None:
    """Written whole, then renamed: a reader never sees half a file."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def check(api, session, docker_url: str, es_url: str, project: str, cfg, usage=None) -> tuple:
    """One round of every check -> (problems, prefixes of the keys that could not be checked,
    what each part answered). A part that cannot be reached is itself a problem, and None."""
    problems, unknown = {}, set()
    seen = {"containers": None, "connectors": None, "disk": None}

    def get(url, **params):
        r = session.get(url, params=params or None, timeout=10)
        r.raise_for_status()  # an error body must not pass for a healthy reply
        return r.json()

    try:
        flt = json.dumps({"label": [f"com.docker.compose.project={project}"]})
        found = get(f"{docker_url}/containers/json", all=1, filters=flt)
        found_problems, listed = containers(found), listed_containers(found)
        problems |= found_problems
        if usage:  # its own failures leave the numbers out, they are no problem of Docker's
            numbers = usage.read(get, docker_url, watched(found))
            listed = [c | numbers.get(c["name"], {}) for c in listed]
        seen["containers"] = listed  # only once all of it could be used
    except Exception as e:
        problems["docker"] = ("health.docker.down", {"error": f"{type(e).__name__}: {e}"})
        unknown.add("container:")
    try:
        found = api.query(_CONNECTORS)["data"]["connectors"]
        found_problems, listed = connectors(found, cfg["queue_max"]), listed_connectors(found)
        problems |= found_problems
        seen["connectors"] = listed
    except Exception as e:
        problems["opencti"] = ("health.opencti.down", {"error": f"{type(e).__name__}: {e}"})
        unknown |= {"connector:", "queue:", "run:"}
    else:
        if cfg.get("run_max_hours"):
            try:  # its own failure is no OpenCTI outage: those keys are only not checked now
                works = [
                    e["node"] for e in api.query(_RUNS, {"f": _RUNNING})["data"]["works"]["edges"]
                ]
                problems |= stuck_runs(works, found, cfg["run_max_hours"], time.time())
            except Exception as e:
                log.warning("runs not checked: %s: %s", type(e).__name__, e)
                unknown.add("run:")
    try:
        health = get(f"{es_url}/_cluster/health")
        found = get(f"{es_url}/_nodes/stats/fs")
        problems |= elastic(health, found, cfg["disk_max"])
        seen["disk"] = disk_used(found)
    except Exception as e:
        problems["elastic"] = ("health.elastic.down", {"error": f"{type(e).__name__}: {e}"})
        unknown.add("elastic:")
    return problems, unknown, seen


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
           "disk_max": settings.get_int("MONITOR_DISK_MAX_PERCENT"),
           "run_max_hours": settings.get_int("MONITOR_RUN_MAX_HOURS", 12)}  # fmt: skip
    interval = settings.get_int("MONITOR_INTERVAL_SECONDS")
    tracker = Tracker(settings.get_int("MONITOR_FAILS_BEFORE_ALERT"))
    api = pycti.OpenCTIApiClient(  # no check at start: an OpenCTI that is down must be reported
        settings.get("OPENCTI_URL"), settings.secret("OPENCTI_TOKEN"), log_level="error",
        perform_health_check=False,
    )  # fmt: skip
    docker_url, es_url = settings.get("MONITOR_DOCKER_URL"), settings.get("MONITOR_ES_URL")
    project, session = settings.get("MONITOR_PROJECT"), requests.Session()
    box = send.outbox(known)
    box_lang = box.langs
    codes = record.Codes(settings.get("ALERT_CODES_FILE", "monitor-codes.json"), prefix="S")
    told = {}  # key -> (problem, code) of what was alerted, for its recovery
    since, recent = {}, []  # key -> first seen; the last recoveries (newest first)
    health_file = Path(settings.get("MONITOR_HEALTH_FILE", "monitor-health.json"))
    history, week = load_history(health_file), vitals.load_hours(load(health_file))
    usage, host, waiting = vitals.Usage(), vitals.Host(), vitals.Waiting()
    backup_file = health_file.with_name("backup.json")
    backup_hours = settings.get_int("MONITOR_BACKUP_MAX_HOURS", 26)
    outbox_file = Path(settings.get("MONITOR_OUTBOX_FILE", "/alerting/outbox.json"))
    started = time.monotonic()
    log.info("watching project %s every %d s -> %s", project, interval, dests or "no destination")
    while True:
        problems, unknown, seen = check(api, session, docker_url, es_url, project, cfg, usage)
        now, ran = time.time(), time.monotonic() - started
        last, unsent = vitals.backup(backup_file), waiting.read(outbox_file, now)
        problems |= vitals.backup_problem(last, backup_hours, now, ran)
        problems |= waiting.problem(unsent, now)
        seen |= {"host": host.read(), "waiting": unsent, "backup": last,
                 "backup_max": backup_hours}  # fmt: skip
        tracker.update(problems, unknown | (set() if unsent is not None else {"outbox"}))
        for key in sorted(k for k in tracker.alerted if k not in told):
            problem, sev = tracker.last[key], severity(key)
            told[key] = problem, codes.next(sev)
            tell(api, box, dests, key, problem, sev, told[key][1], box_lang, "alert.stack")
        for key in sorted(k for k in told if k not in tracker.alerted):
            problem, code = told.pop(key)
            tell(api, box, dests, key, problem, severity(key), code, box_lang, "alert.stack.ok")
            recent = [{"key": key, "text": problem[0], "values": problem[1], "code": code,
                       "since": since.get(key), "at": time.time()}, *recent][:RECENT]  # fmt: skip
        now = time.time()
        since = {k: since.get(k, now) for k in tracker.last}
        try:
            history = sample(history, seen, now)
            week = vitals.hours(week, tracker.alerted, now)
            save(health_file, snapshot(tracker, told, since, recent, now, interval)
                 | {"parts": seen, "history": history, "hours": week})  # fmt: skip
        except OSError as e:  # the alerts matter more than the page
            log.error("health file %s not written: %s", health_file, e)
        time.sleep(interval)


def severity(key: str) -> str:
    """OpenCTI or its database down, or the disk full: critical. The rest: high."""
    if key in ("opencti", "elastic", "elastic:status", "elastic:disk"):
        return "critical"
    core = ("opencti", "worker", "elasticsearch", "rabbitmq", "redis", "minio")
    if key.startswith("container:") and any(f"-{c}-" in key for c in core):
        return "critical"
    return "high"


def tell(api, box, dests, key, problem, sev, code, langs, which) -> None:
    """One stack alert or recovery: logged, in full as an OpenCTI note, the code to Telegram;
    texts in each of the ALERT_LANG languages."""
    log.warning("HEALTH %s %s %s -> %s", "OK" if which.endswith("ok") else "ALERT", code,
                say(problem), dests or "no destination")  # fmt: skip

    def text(key: str, lang: str) -> str:
        values = {"code": code, "severity": t(f"alert.sev.{sev}", lang),
                  "problem": say(problem, lang)}  # fmt: skip
        return t(key, lang, **values)

    detail = send.each(langs, lambda lg: say(problem, lg))
    try:
        record.post(api, record.note(code, sev, text(f"{which}.abstract", langs[0]),
                                     f"{detail}\n\n({key})", []))  # fmt: skip
    except Exception as e:  # the code still goes out; the details are in this log
        log.error("stack alert %s: note not stored in OpenCTI: %s: %s", code,
                  type(e).__name__, e)  # fmt: skip
    short = send.each(langs, lambda lg: text(which, lg))
    box.put(dests, short, short)


if __name__ == "__main__":
    main()
