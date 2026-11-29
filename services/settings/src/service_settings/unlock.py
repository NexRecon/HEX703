"""Leaked logins and paid unlocks for the Search tab (#178, D13). The only code in HEX703 that
spends LeakRadar points; everything else is free reads (service_settings.leakradar).

A login is unlocked only when all of these hold:
- an admin pressed Unlock after seeing the cost (a POST from the page, never a loop or a score);
- the day's spend plus this unlock stays within the daily cap, which an admin sets in Settings
  (0, the default, means spending is off);
- LeakRadar itself charges only newly unlocked logins (already unlocked ones are free again).
Every unlock is written to the ledger with the real points spent (points before minus after).
Passwords are shown to admins on the page; they never go into OpenCTI.
"""

import json
import os
import re
import tempfile
import threading
import urllib.parse
from datetime import UTC, datetime

from service_settings import leakradar
from service_settings.rules import FormError

GROUPS = ("employees", "customers", "third_parties")
CAP_FILE = "leakradar-spend.json"
LEDGER = "leakradar-ledger.jsonl"
MAX_CAP = 100000
_DOMAIN = re.compile(r"(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_LOCK = threading.Lock()  # one unlock at a time: the cap check and the spend stay together


def target_kind(target: str) -> str:
    """'domain' or 'email' (an e-mail address or a username); refused otherwise."""
    target = target.strip().lower()
    if _DOMAIN.fullmatch(target):
        return "domain"
    if 3 <= len(target) <= 254 and target.isprintable() and " " not in target:
        return "email"
    raise FormError("settings.logins.error.target")


def counts(key: str, domain: str, session=leakradar.requests) -> dict:
    """Compromised logins per group for a domain (free; counts toward the daily search quota)."""
    path = f"/search/domain/{urllib.parse.quote(domain, safe='')}?light=false"
    found = leakradar._call(key, "GET", path, session=session)
    if not isinstance(found, dict):
        raise leakradar.LeakRadarError("LeakRadar GET /search/domain: not a report")
    return {g: int(found.get(f"{g}_compromised") or 0) for g in GROUPS}


def logins(key: str, target: str, group: str, page: int = 1, page_size: int = 25,
           session=leakradar.requests) -> dict:  # fmt: skip
    """One page of logins, locked and unlocked, without unlocking anything:
    {"items": [...], "total": n, "total_unlocked": m}."""
    kind = target_kind(target)
    params = urllib.parse.urlencode({"page": page, "page_size": page_size})
    if kind == "domain":
        if group not in GROUPS:
            raise FormError("settings.logins.error.target")
        path = f"/search/domain/{urllib.parse.quote(target, safe='')}/{group}?{params}"
        found = leakradar._call(key, "GET", path, session=session)
    else:
        found = leakradar._call(key, "POST", f"/search/email?{params}", {"email": target},
                                session=session)  # fmt: skip
    if not isinstance(found, dict) or not isinstance(found.get("items"), list):
        raise leakradar.LeakRadarError("LeakRadar logins: not a list")
    return found


def locked(found: dict) -> int:
    return max(0, int(found.get("total") or 0) - int(found.get("total_unlocked") or 0))


# --- the daily cap and the ledger, in the settings volume ----------------------------------


def read_cap(state_dir: str) -> int:
    try:
        with open(os.path.join(state_dir, CAP_FILE), encoding="utf-8") as f:
            cap = json.load(f).get("daily_cap", 0)
    except (OSError, ValueError, AttributeError):
        return 0
    return cap if isinstance(cap, int) and 0 <= cap <= MAX_CAP else 0


def set_cap(state_dir: str, value: str) -> int:
    value = value.strip()
    if not value.isascii() or not value.isdigit() or int(value) > MAX_CAP:
        raise FormError("settings.logins.error.cap")
    fd, tmp = tempfile.mkstemp(dir=state_dir, prefix=".spend-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"daily_cap": int(value)}, f)
    os.replace(tmp, os.path.join(state_dir, CAP_FILE))
    return int(value)


def ledger(state_dir: str) -> list[dict]:
    try:
        with open(os.path.join(state_dir, LEDGER), encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict)]


def spent_today(state_dir: str, now: datetime) -> int:
    day = now.astimezone(UTC).strftime("%Y-%m-%d")
    return sum(int(r.get("points") or 0) for r in ledger(state_dir)
               if str(r.get("at", "")).startswith(day))  # fmt: skip


def unlock(key: str, target: str, group: str, how_many: int, state_dir: str, user: str,
           now: datetime | None = None, session=leakradar.requests) -> list[dict]:  # fmt: skip
    """Unlock up to `how_many` locked logins, after the cap check; ledger the real spend.
    -> the logins LeakRadar returned (with passwords: for the page only)."""
    now = now or datetime.now(UTC)
    kind = target_kind(target)
    target = target.strip().lower()
    if kind == "domain" and group not in GROUPS:
        raise FormError("settings.logins.error.target")
    if how_many < 1:
        raise FormError("settings.logins.error.nothing")
    with _LOCK:
        cap = read_cap(state_dir)
        if cap == 0:
            raise FormError("settings.logins.error.off")
        if spent_today(state_dir, now) + how_many > cap:
            raise FormError("settings.logins.error.over_cap")
        before = leakradar.points(key, session=session)
        if how_many > before:
            raise FormError("settings.logins.error.points")
        query = urllib.parse.urlencode({"max": how_many})
        if kind == "domain":
            path = f"/search/domain/{urllib.parse.quote(target, safe='')}/{group}/unlock?{query}"
            found = leakradar._call(key, "POST", path, session=session)
        else:
            found = leakradar._call(key, "POST", f"/search/email/unlock?{query}",
                                    {"email": target}, session=session)  # fmt: skip
        after = leakradar.points(key, session=session)
        items = [i for i in found if isinstance(i, dict)] if isinstance(found, list) else []
        row = {"at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "user": user, "target": target,
               "group": group if kind == "domain" else "", "max": how_many,
               "unlocked": len(items), "points": max(0, before - after),
               "points_before": before, "points_after": after}  # fmt: skip
        path = os.path.join(state_dir, LEDGER)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    return items
