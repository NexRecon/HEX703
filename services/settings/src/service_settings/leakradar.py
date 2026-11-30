"""LeakRadar in the Setup tab (#137): the account's monitors, a monitor's on/off switch, the
points left, and the API key (replaced, never read back to the page). #143: adding a dark web
watch, and one dark web post read in full for the reveal page.

Only these LeakRadar calls exist here, and none spends points (LeakRadar API 1.0.0):
GET /notifications, GET /profile, PATCH /notifications/{id}/active {"is_active": bool},
GET /notification_methods, POST /notifications (type dark_web, auto_unlock false),
GET /search/dark-web/post/{id}, POST /search/dark-web and GET /search/dark-web/sources (the
Search tab, #161, #176).
Redirects are not followed (they would carry the key elsewhere), and no error message holds a
response body or the key.
"""

import re
import urllib.parse
from dataclasses import dataclass
from datetime import datetime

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
    if on and any(str(m.get("id")) == monitor_id and m.get("auto_unlock")
                  for m in monitors(key, session=session)):  # fmt: skip
        raise FormError("settings.setup.error.leakradar_auto_unlock")  # it would spend past the cap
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
SAVE_PAGE = 100  # posts read per call when saving (LeakRadar's page maximum)
SAVE_CAP = 1000  # "all" saves at most this many posts at once
FIELDS = ("all", "title", "content", "author")  # where the word is looked for (#176)
SORTS = {"indexed": "ingested_at", "published": "published_at"}
COUNTS = ("25", "100", "250", "all")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass(frozen=True)
class Search:
    """One dark web search with its options, validated (#176)."""

    query: str
    field: str = "all"
    date_from: str = ""
    date_to: str = ""
    sources: tuple[str, ...] = ()
    sort: str = "indexed"
    count: str = "25"

    def wanted(self, total: int) -> int:
        """How many posts a save takes."""
        return min(total, SAVE_CAP if self.count == "all" else int(self.count))


def _real_date(text: str) -> bool:
    try:
        return bool(_DATE.fullmatch(text)) and bool(datetime.strptime(text, "%Y-%m-%d"))
    except ValueError:
        return False


def search_from(form: dict) -> Search:
    """The options from a query string or form ({name: [values]}); refused before any call."""

    def one(name: str, default: str = "") -> str:
        return (form.get(name) or [default])[0].strip()

    query = one("q")
    if not 2 <= len(query) <= 254 or not query.isprintable():
        raise FormError("settings.setup.error.leakradar_term")
    sources = tuple(dict.fromkeys(v.strip() for v in form.get("source", []) if v.strip()))
    found = Search(query, one("field", "all"), one("from"), one("to"), sources,
                   one("sort", "indexed"), one("count", "25"))  # fmt: skip
    dates_ok = all(not d or _real_date(d) for d in (found.date_from, found.date_to))
    sources_ok = len(sources) <= 20 and all(
        len(x) <= 100 and x.isprintable() and "," not in x for x in sources
    )  # "," splits them
    if found.field not in FIELDS or found.sort not in SORTS or found.count not in COUNTS \
            or not dates_ok or not sources_ok:  # fmt: skip
        raise FormError("settings.search.error.options")
    return found


def dark_web_search(key: str, search: Search, page: int = 1, page_size: int = SEARCH_PAGE,
                    session=requests) -> dict:  # fmt: skip
    """One page of dark web posts for `search`: {"items": [...], "total": n}. Free."""
    if not key:
        raise FormError("settings.setup.leakradar_key_unset")
    body = {"query": search.query} if search.field == "all" else {search.field: search.query}
    params = {"page": page, "page_size": page_size, "sort_by": SORTS[search.sort],
              "sort_order": "desc"}  # fmt: skip
    if search.date_from:
        params["date_from"] = f"{search.date_from}T00:00:00Z"
    if search.date_to:
        params["date_to"] = f"{search.date_to}T23:59:59Z"
    if search.sources:
        params["sources"] = ",".join(search.sources)
    path = "/search/dark-web?" + urllib.parse.urlencode(params)
    found = _call(key, "POST", path, body, session=session)
    if not isinstance(found, dict) or not isinstance(found.get("items"), list):
        raise LeakRadarError("LeakRadar POST /search/dark-web: not a search result")
    return found


def dark_web_sources(key: str, session=requests) -> list[str]:
    """The forums LeakRadar indexes, for the forum filter."""
    found = _call(key, "GET", "/search/dark-web/sources", session=session)
    names = [x.get("name") for x in (found or {}).get("sources", []) if isinstance(x, dict)]
    return sorted(n for n in names if isinstance(n, str) and n)
