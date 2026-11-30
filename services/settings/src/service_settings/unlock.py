"""Leaked logins and paid unlocks for the Search tab (#178, D13). The only code in HEX703 that
spends LeakRadar points; everything else is free reads (service_settings.leakradar).

A login is unlocked only when all of these hold:
- an admin pressed Unlock after seeing the cost (a POST from the page, never a loop or a score);
- the day's spend plus this unlock stays within the daily cap, which an admin sets in Settings
  (0, the default, means spending is off);
- LeakRadar itself charges only newly unlocked logins (already unlocked ones are free again).
The ledger reserves before it spends: a "reserved, up to N points" row is written first and
counts against the cap at once; the real points (before minus after, never fewer than the logins
returned) settle it afterwards. A failure in between (timeout, crash) leaves the whole reservation
counted, never less. An unreadable ledger stops spending until an admin repairs it (repair()).
Passwords are shown to admins on the page; Save to OpenCTI stores them in the Report (D13, #203).
"""

import json
import os
import re
import tempfile
import threading
import urllib.parse
import uuid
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


def _rows(state_dir: str, strict: bool) -> list[dict]:
    """Ledger lines. strict: a line that cannot be read stops spending (it may be a reservation)."""
    try:
        with open(os.path.join(state_dir, LEDGER), encoding="utf-8") as f:
            lines = [line for line in f if line.strip()]
    except FileNotFoundError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if not isinstance(row, dict):
            if strict:
                raise FormError("settings.logins.error.ledger")
            continue
        rows.append(row)
    return rows


def ledger(state_dir: str, strict: bool = False) -> list[dict]:
    """One row per unlock: the reservation merged with its settlement, if any."""
    merged: dict[str, dict] = {}
    for row in _rows(state_dir, strict):
        rid = str(row.get("id") or len(merged))
        merged[rid] = {**merged.get(rid, {}), **row}
    return list(merged.values())


def spent_today(state_dir: str, now: datetime, strict: bool = False) -> int:
    """Points spent today: the settled points, or the whole reservation when not settled."""
    day = now.astimezone(UTC).strftime("%Y-%m-%d")
    return sum(int(r.get("points", r.get("reserved", 0)) or 0) for r in ledger(state_dir, strict)
               if str(r.get("at", "")).startswith(day))  # fmt: skip


def repair(state_dir: str, user: str, now: datetime) -> int:
    """Move unreadable ledger lines to a side file; each is replaced by a row reserving the most a
    day may spend, so spending stays off until tomorrow (UTC) instead of guessing what the line
    held. -> lines moved."""
    path = os.path.join(state_dir, LEDGER)
    with _LOCK:
        try:
            with open(path, encoding="utf-8") as f:
                lines = [line.rstrip("\n") for line in f if line.strip()]
        except FileNotFoundError:
            return 0
        bad = [line for line in lines if not _readable(line)]
        if not bad:
            return 0
        fd = os.open(path + ".broken", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in bad))
        rows = [line for line in lines if _readable(line)] + [
            json.dumps(
                {
                    "id": uuid.uuid4().hex,
                    "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "user": user,
                    "repaired": True,
                    "reserved": MAX_CAP,
                }
            )  # fmt: skip
            for _ in bad
        ]
        fd, tmp = tempfile.mkstemp(dir=state_dir, prefix=".ledger-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("".join(r + "\n" for r in rows))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    return len(bad)


def _readable(line: str) -> bool:
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


def _append(state_dir: str, row: dict) -> None:
    fd = os.open(os.path.join(state_dir, LEDGER), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
        f.flush()
        os.fsync(f.fileno())


def unlock(key: str, target: str, group: str, how_many: int, state_dir: str, user: str,
           now: datetime | None = None, session=leakradar.requests,
           ) -> tuple[list[dict], int]:  # fmt: skip
    """Unlock up to `how_many` locked logins, after the cap check; reserve, spend, settle.
    -> (the logins LeakRadar returned, with passwords; the points spent)."""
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
        if spent_today(state_dir, now, strict=True) + how_many > cap:
            raise FormError("settings.logins.error.over_cap")
        before = leakradar.points(key, session=session)
        if how_many > before:
            raise FormError("settings.logins.error.points")
        rid = uuid.uuid4().hex
        reservation = {"id": rid, "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "user": user,
                       "target": target, "group": group if kind == "domain" else "",
                       "max": how_many, "reserved": how_many, "points_before": before}  # fmt: skip
        _append(state_dir, reservation)  # counts against the cap before anything is spent
        query = urllib.parse.urlencode({"max": how_many})
        if kind == "domain":
            path = f"/search/domain/{urllib.parse.quote(target, safe='')}/{group}/unlock?{query}"
            found = leakradar._call(key, "POST", path, session=session)
        else:
            found = leakradar._call(key, "POST", f"/search/email/unlock?{query}",
                                    {"email": target}, session=session)  # fmt: skip
        items = [i for i in found if isinstance(i, dict)] if isinstance(found, list) else []
        try:
            after = leakradar.points(key, session=session)
            # never below the logins returned: points bought meanwhile must not hide a charge
            spent = max(len(items), min(how_many, before - after))
        except (
            leakradar.LeakRadarError
        ):  # charged, but the balance is unknown: count the reservation
            after, spent = None, how_many
        _append(
            state_dir, {"id": rid, "unlocked": len(items), "points": spent, "points_after": after}
        )
    return items, spent
