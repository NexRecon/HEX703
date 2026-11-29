"""LeakRadar in the Setup tab (#137): the account's monitors, a monitor's on/off switch, the
points left, and the API key (replaced, never read back to the page).

Only these three LeakRadar calls exist here, and none spends points (LeakRadar API 1.0.0):
GET /notifications, GET /profile, PATCH /notifications/{id}/active {"is_active": bool}.
Redirects are not followed (they would carry the key elsewhere), and no error message holds a
response body or the key.
"""

import re

import requests

from service_settings import setup
from service_settings.rules import FormError

BASE_URL = "https://api.leakradar.io"
KEY = re.compile(r"[A-Za-z0-9._~+/=-]{20,512}")  # one token, no space or line break


class LeakRadarError(RuntimeError):
    pass


def _call(key: str, method: str, path: str, body=None, session=requests):
    try:
        r = session.request(method, BASE_URL + path, json=body, timeout=10, allow_redirects=False,
                            headers={"Authorization": f"Bearer {key}",
                                     "Accept": "application/json"})  # fmt: skip
    except requests.RequestException as e:
        raise LeakRadarError(f"LeakRadar {method} {path}: {type(e).__name__}") from None
    if r.status_code != 200:
        raise LeakRadarError(f"LeakRadar {method} {path}: HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise LeakRadarError(f"LeakRadar {method} {path}: not JSON") from None


def monitors(key: str, session=requests) -> list[dict]:
    found = _call(key, "GET", "/notifications", session=session)
    if not isinstance(found, list) or not all(isinstance(m, dict) for m in found):
        raise LeakRadarError("LeakRadar GET /notifications: not a list of monitors")
    return found


def points(key: str, session=requests) -> int:
    """Points left: the plan's for this period, then those bought on top."""
    p = _call(key, "GET", "/profile", session=session)
    try:
        return int(p.get("subscription_points") or 0) + int(p.get("extra_points") or 0)
    except (AttributeError, TypeError, ValueError):
        raise LeakRadarError("LeakRadar GET /profile: no points in the reply") from None


def set_active(key: str, monitor_id: str, on: bool, session=requests) -> None:
    if not key:
        raise FormError("settings.setup.leakradar_key_unset")
    if not monitor_id.isascii() or not monitor_id.isdigit():
        raise FormError("settings.error.unknown")
    _call(key, "PATCH", f"/notifications/{int(monitor_id)}/active", {"is_active": on},
          session=session)  # fmt: skip


def read_key(path: str) -> str:
    """The key, or "" while the file is missing, empty or a placeholder."""
    if not setup.bot_is_set(path):  # same test: present, not empty, not CHANGE_ME
        return ""
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def replace_key(path: str, value: str) -> None:
    value = value.strip()
    if not KEY.fullmatch(value):
        raise FormError("settings.setup.error.leakradar_key")
    with setup.LOCK:
        setup.write_in_place(path, value + "\n")
