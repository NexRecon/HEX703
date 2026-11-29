"""LeakRadar in the Setup tab (#137): the account's monitors, a monitor's on/off switch, the
points left, and the API key (replaced, never read back to the page). #143: adding a dark web
watch, and one dark web post read in full for the reveal page.

Only these LeakRadar calls exist here, and none spends points (LeakRadar API 1.0.0):
GET /notifications, GET /profile, PATCH /notifications/{id}/active {"is_active": bool},
GET /notification_methods, POST /notifications (type dark_web, auto_unlock false),
GET /search/dark-web/post/{id}, POST /search/dark-web (the Search tab, #161).
Redirects are not followed (they would carry the key elsewhere), and no error message holds a
response body or the key.
"""

import re
import urllib.parse

import requests

from service_settings import setup
from service_settings.rules import FormError

BASE_URL = "https://api.leakradar.io"
KEY = re.compile(r"[A-Za-z0-9._~+/=-]{20,512}")  # one token, no space or line break


POST_ID = re.compile(r"[!-~]{1,512}")  # a dark web post id: printable, no space (real: ":./%")


class LeakRadarError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _call(key: str, method: str, path: str, body=None, session=requests):
    try:
        r = session.request(method, BASE_URL + path, json=body, timeout=10, allow_redirects=False,
                            headers={"Authorization": f"Bearer {key}",
                                     "Accept": "application/json"})  # fmt: skip
    except requests.RequestException as e:
        raise LeakRadarError(f"LeakRadar {method} {path}: {type(e).__name__}") from None
    if r.status_code not in (200, 201):
        raise LeakRadarError(f"LeakRadar {method} {path}: HTTP {r.status_code}", r.status_code)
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


def add_dark_web_watch(key: str, term: str, session=requests) -> None:
    """A dark_web monitor for `term`, alerting on the account's first channel. Never auto
    unlock: a dark web hit costs nothing, and nothing here may spend points."""
    term = term.strip()
    if not key:
        raise FormError("settings.setup.leakradar_key_unset")
    if not 2 <= len(term) <= 254 or not term.isprintable():  # one line, no control characters
        raise FormError("settings.setup.error.leakradar_term")
    channels = _call(key, "GET", "/notification_methods", session=session)
    if not isinstance(channels, list) or not channels or not isinstance(channels[0], dict):
        raise FormError("settings.setup.error.leakradar_no_channel")
    body = {"type": "dark_web", "method_id": channels[0].get("id"),
            "filters": {"query": term}, "auto_unlock": False}  # fmt: skip
    try:
        _call(key, "POST", "/notifications", body, session=session)
    except LeakRadarError as e:
        if e.status == 409:
            raise FormError("settings.setup.error.leakradar_watched") from None
        raise


def post(key: str, post_id: str, session=requests) -> dict:
    """One dark web post in full, for the reveal page: shown, never stored."""
    if not key:
        raise FormError("settings.setup.leakradar_key_unset")
    if not POST_ID.fullmatch(post_id) or post_id in (".", ".."):  # dot segments stay unencoded
        raise FormError("settings.error.unknown")
    segment = urllib.parse.quote(post_id, safe="")  # fully encoded: "/" or ".." stay inside
    found = _call(key, "GET", f"/search/dark-web/post/{segment}", session=session)
    if not isinstance(found, dict):
        raise LeakRadarError("LeakRadar GET /search/dark-web/post: not a post")
    return found


SEARCH_PAGE = 25  # newest posts shown per search


def dark_web_search(key: str, query: str, session=requests) -> dict:
    """The newest dark web posts that mention `query`: {"items": [...], "total": n}. Free."""
    query = query.strip()
    if not key:
        raise FormError("settings.setup.leakradar_key_unset")
    if not 2 <= len(query) <= 254 or not query.isprintable():
        raise FormError("settings.setup.error.leakradar_term")
    found = _call(key, "POST", f"/search/dark-web?page_size={SEARCH_PAGE}", {"query": query},
                  session=session)  # fmt: skip
    if not isinstance(found, dict) or not isinstance(found.get("items"), list):
        raise LeakRadarError("LeakRadar POST /search/dark-web: not a search result")
    return found
