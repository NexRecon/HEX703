"""Numbers for the Health dashboard (#250): CPU and memory of each container and of the PC, the
newest backup, the alerts not sent yet, and one state per hour of the last week. What could not be
read is None. Only the backup's age and alerts that stay unsent are problems here."""

import json
import math
import time
from pathlib import Path

import requests

HOUR = 3600
WEEK = 168  # hours kept
STUCK_SECONDS = 1800  # alerts waiting longer than this are not only being gathered
USAGE_SECONDS = 30  # at most this long for all containers' numbers in one round (#280)


class Usage:
    """CPU (percent of the whole PC) and memory (bytes) of each container, from the Docker proxy.
    CPU is the work since the round before, so the first round has none."""

    def __init__(self):
        self.before: dict[str, tuple[int, int]] = {}

    def read(self, get, docker_url: str, listing: list[dict], clock=time.monotonic,
             budget: float = USAGE_SECONDS) -> dict[str, dict]:  # fmt: skip
        """{container name: {"cpu", "mem"}}; `get(url)` -> JSON. One container that cannot answer
        (stopped since the list) is left out; a time-out or refusal, or the round's `budget` of
        seconds used up, ends the round: 26 slow answers would hold up the checks (#280)."""
        found, now, end = {}, {}, clock() + budget
        for c in listing:
            if c.get("State") != "running" or not c.get("Id"):
                continue
            if clock() > end:
                break
            url = f"{docker_url}/containers/{c['Id']}/stats?stream=false&one-shot=true"
            try:
                cpu, mem = self._numbers(get(url))
            except (requests.Timeout, requests.ConnectionError):
                break
            except Exception:
                continue
            now[c["Id"]] = cpu
            busy = None
            if (old := self.before.get(c["Id"])) and cpu[1] > old[1] and cpu[0] >= old[0]:
                busy = min(100 * (cpu[0] - old[0]) / (cpu[1] - old[1]), 100.0)
            found[c["Names"][0].lstrip("/")] = {"cpu": busy, "mem": mem}
        self.before = now
        return found

    @staticmethod
    def _numbers(s: dict) -> tuple[tuple[int, int], int]:
        cpu, mem = s["cpu_stats"], s["memory_stats"]
        cache = (mem.get("stats") or {}).get("inactive_file") or 0  # can be dropped: not "used"
        total = int(cpu["cpu_usage"]["total_usage"]), int(cpu["system_cpu_usage"])
        return total, max(int(mem["usage"]) - int(cache), 0)


class Host:
    """The PC itself: inside a container /proc/stat, meminfo, loadavg and uptime are the host's."""

    def __init__(self, proc: str = "/proc"):
        self.proc, self.before = Path(proc), None

    def read(self) -> dict | None:
        try:
            fields = [int(x) for x in (self.proc / "stat").read_text().split("\n")[0].split()[1:9]]
            total, idle = sum(fields), fields[3] + fields[4]
            lines = (self.proc / "meminfo").read_text().splitlines()
            info = dict(line.split(":", 1) for line in lines if ":" in line)
            all_mem, free = (int(info[k].split()[0]) * 1024 for k in ("MemTotal", "MemAvailable"))
            load = float((self.proc / "loadavg").read_text().split()[0])
            up = float((self.proc / "uptime").read_text().split()[0])
        except (OSError, ValueError, KeyError, IndexError):
            return None
        cpu = None
        if self.before and total > self.before[0]:
            worked = total - self.before[0] - (idle - self.before[1])
            cpu = min(max(100 * worked / (total - self.before[0]), 0.0), 100.0)
        self.before = total, idle
        return {"cpu": cpu, "mem": 100 * (1 - free / all_mem) if all_mem else None,
                "mem_total": all_mem, "load": load, "up": up}  # fmt: skip


def finite(value) -> float | None:
    """A number as it can be shown and kept, else None (a bool, text, NaN, a too large one)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def backup(path: Path) -> dict | None:
    """What backup.sh last wrote: {"at", "bytes", "seconds", "kept"}; None when there is none."""
    try:
        data = json.loads(path.read_text())
        found = {k: finite(data.get(k)) for k in ("at", "bytes", "seconds", "kept")}
    except (OSError, ValueError, AttributeError):
        return None
    return found if found["at"] is not None else None


def backup_problem(last: dict | None, max_hours: int, now: float, running: float) -> dict:
    """`running`: how long this monitor has run. The nightly backup restarts it, so one that runs
    that long without ever being told of a backup says there is none."""
    if not max_hours:
        return {}
    limit = max_hours * HOUR
    if last is None:
        return {"backup": ("health.backup.none", {"hours": max_hours})} if running > limit else {}
    age = now - last["at"]
    if age <= limit:
        return {}
    return {"backup": ("health.backup.old", {"hours": int(age // HOUR), "max": max_hours})}


class Waiting:
    """Alerts in alerting's outbox that were not sent yet: how many, and since when the oldest of
    them has waited. A front item that changes means delivery goes on, so steady sending never
    counts as stuck (#280)."""

    def __init__(self):
        self.since: float | None = None  # when the longest-waiting front item was first seen
        self.fronts: dict[str, tuple] = {}  # destination -> (its front item, first seen)

    def read(self, path: Path, now: float) -> int | None:
        """Counted only: who they go to and what they say stays where it is (the front items are
        compared, never kept anywhere else)."""
        try:
            if not path.parent.is_dir():
                return None
            boxes = json.loads(path.read_text()) if path.exists() else []  # none: nothing queued
            n = sum(len(d["items"]) + int(d.get("extra", 0)) for d in boxes)
            front = {json.dumps(d["dest"]): d["items"][0] for d in boxes if d["items"]}
        except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError,
                RecursionError):  # fmt: skip
            return None  # a broken file (Infinity, nested too deep) must not stop the monitor
        # each destination on its own: one that delivers must not hide one that is stuck
        old = self.fronts
        self.fronts = {
            k: old[k] if k in old and old[k][0] == v else (v, now) for k, v in front.items()
        }
        self.since = min((t for _, t in self.fronts.values()), default=now if n else None)
        return n

    def problem(self, n: int | None, now: float) -> dict:
        if not n or self.since is None or now - self.since < STUCK_SECONDS:
            return {}
        minutes = int((now - self.since) // 60)
        return {"outbox": ("health.outbox.stuck", {"n": n, "minutes": minutes})}


GROUPS = {  # group of the Health tab -> the keys that make it bad
    "containers": ("docker", "container:"),
    "connectors": ("opencti", "connector:", "run:"),
    "queues": ("opencti", "queue:"),
    "elastic": ("elastic",),  # also elastic:status
    "disk": ("elastic", "elastic:disk"),
    "backup": ("backup",),
    "alerts": ("outbox",),
}


def is_bad(group: str, keys) -> bool:
    return any(k == p or (p.endswith(":") and k.startswith(p)) or
               (group == "elastic" and k == "elastic:status")
               for k in keys for p in GROUPS[group])  # fmt: skip


def hours(kept: list, alerted, now: float) -> list:
    """The last week, one entry an hour: {"at": start of the hour, "bad": [groups]}. A group that
    was bad once in an hour is bad in it; an hour without an entry was not watched."""
    start = now - now % HOUR
    bad = {g for g in GROUPS if is_bad(g, alerted)}
    kept = [h for h in kept if start - WEEK * HOUR < h["at"] < start + 1]
    if kept and kept[-1]["at"] == start:
        bad |= set(kept[-1]["bad"])
        kept = kept[:-1]
    return [*kept, {"at": start, "bad": [g for g in GROUPS if g in bad]}]


def load_hours(state) -> list:
    """The kept week from the health file, so a restart does not empty it."""
    try:
        found = [{"at": finite(h["at"]), "bad": [g for g in GROUPS if g in h["bad"]]}
                 for h in state["hours"]]  # fmt: skip
        return [h for h in found if h["at"] is not None]
    except (KeyError, TypeError):
        return []
