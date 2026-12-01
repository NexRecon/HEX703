"""Says when a polling add-on last completed a pass and when the next one is overdue (#242), so a
container that runs but does nothing is seen. The file HEARTBEAT_FILE (set in the Dockerfile) is in
the state volume: a restart, such as the nightly backup, must not make an overdue pass look new.
Without HEARTBEAT_FILE nothing is kept.

The image's health check:  python -m hex_common.heartbeat   (exit 1: overdue)
"""

import json
import logging
import os
import sys
import time
from pathlib import Path

from hex_common import settings

log = logging.getLogger("hex_common.heartbeat")
GRACE = 1800  # seconds a pass may take beyond its interval, and a start gets for its first pass


def _path() -> Path | None:
    name = settings.get("HEARTBEAT_FILE", "")
    return Path(name) if name else None


def _read(path: Path) -> dict | None:
    """{"last": time of the last completed pass or None, "due": time the next one must be done};
    None when there is no usable file."""
    try:
        data = json.loads(path.read_text())
        return {"last": data["last"], "due": float(data["due"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write(last: float | None, due: float) -> None:
    path = _path()
    if path is None:
        return
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"last": last, "due": due}))
        os.replace(tmp, path)
    except OSError as e:  # the work matters more; the check then finds the old file overdue
        log.error("heartbeat not written: %s", e)


def start(every: float) -> None:
    """At the start, before the first pass: what was due stays due, with time for one pass."""
    path, now = _path(), time.time()
    if path is None:
        return
    old = _read(path)
    if old is None:
        _write(None, now + 2 * every + GRACE)
    else:  # never later than a pass completed now would give (a shorter interval, a moved clock)
        latest = now + 2 * every + GRACE
        _write(old["last"], min(max(old["due"], now + GRACE), latest))


def beat(every: float) -> None:
    """A pass is complete; the next starts in `every` seconds. One failed pass is not overdue."""
    now = time.time()
    _write(now, now + 2 * every + GRACE)


def overdue() -> str:
    """Why the check fails, or ""."""
    path = _path()
    if path is None or not path.exists():
        return ""  # this process keeps none (another command of the same image)
    state = _read(path)
    if state is None:
        return f"{path} is not readable"
    if time.time() <= state["due"]:
        return ""
    last = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(state["last"])) if state["last"] else "-"
    return f"overdue: last completed pass {last}"


if __name__ == "__main__":
    why = overdue()
    print(why or "ok")
    sys.exit(1 if why else 0)
