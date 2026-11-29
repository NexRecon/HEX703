"""LeakRadar API client: free reads only. Ported from hex-platform collectors/leakradar.

Spending points is impossible by design (#10): a GET's path must be one of FREE_PATHS, the
only POST is the dark web search (FREE_POSTS, #149: checked to spend 0 points), and a
parameter naming unlock is refused before any request is built. There is no unlock, export or
monitor-changing call to reach.
LeakRadar can still unlock on its own side when a monitor has auto_unlock on; the dry run
warns about those (see __main__).

Responses carry personal data, so no message here includes a response body or the token.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://api.leakradar.io"
USER_AGENT = "hex703-connector-leakradar"

# Free GET endpoints (LeakRadar.io API 1.0.0). Several other GETs take auto_unlock and spend.
FREE_PATHS = [
    re.compile(p)
    for p in (
        r"/notifications",
        r"/notification_runs",
        r"/notification_runs/\d+/items",
        r"/search/dark-web/post/[A-Za-z0-9%._~-]+",
    )  # one post in full (#174), id encoded
]
FREE_POSTS = ["/search/dark-web"]  # a search: returns posts, unlocks nothing


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would skip FREE_PATHS and carry the token elsewhere: surface it as an error."""

    def redirect_request(self, *args, **kwargs):
        return None


_NO_REDIRECTS = urllib.request.build_opener(_RefuseRedirect)


class LeakRadarError(RuntimeError):
    """A failed LeakRadar call. Carries the HTTP status when there is one."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class SpendRefused(LeakRadarError):
    """A request that is not a known free read. Never retried."""


class LeakRadarClient:
    def __init__(
        self,
        token: str,
        base_url: str = BASE_URL,
        timeout: float = 30.0,
        retries: int = 3,
        opener=None,
    ):
        if not token:
            raise LeakRadarError("LeakRadar token is empty")
        self._token = token
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self._open = opener or _NO_REDIRECTS.open  # injectable: tests never touch the network

    def _get(self, path: str, params: dict | None = None, body: dict | None = None):
        """A free read: GET on FREE_PATHS, or, with a body, POST on FREE_POSTS."""
        params, method = params or {}, "GET" if body is None else "POST"
        allowed = path in FREE_POSTS if body is not None else any(
            p.fullmatch(path) for p in FREE_PATHS)  # fmt: skip
        if not allowed:
            raise SpendRefused(f"refusing {method} {path}: not a free LeakRadar read")
        if any("unlock" in k.lower() for k in [*params, *(body or {})]):
            raise SpendRefused(f"refusing {method} {path}: unlock parameter")
        url = f"{self.base_url}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(
            url,
            method=method,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        last = ""
        for attempt in range(self.retries):
            try:
                with self._open(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8") or "{}")
            except urllib.error.HTTPError as e:
                e.close()
                if e.code == 401:
                    raise LeakRadarError("LeakRadar rejected the token (401)", 401) from None
                if e.code < 500 and e.code != 429:  # 3xx too: redirects are refused
                    raise LeakRadarError(f"LeakRadar {method} {path}: {e.code}", e.code) from None
                last = f"HTTP {e.code}"
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last = type(e).__name__
            if attempt < self.retries - 1:
                time.sleep(2**attempt)
        raise LeakRadarError(
            f"LeakRadar {method} {path} failed after {self.retries} tries ({last})"
        )

    def notifications(self) -> list[dict]:
        """The account's monitors (what LeakRadar watches), with their auto_unlock setting."""
        data = self._get("/notifications")
        if not isinstance(data, list):  # never hide monitors: the auto_unlock warning reads them
            raise LeakRadarError("LeakRadar /notifications did not return a list")
        return data

    def notification_runs(self, sent_after: str, page_size: int = 100) -> list[dict]:
        """Every notification run (what fired) sent at or after `sent_after` (ISO time)."""
        # Read until an empty or short page, not until `total`: a run arriving mid-read shifts
        # pages, so one run shows twice (deduplicated by id) and counting would stop too early.
        runs, page = {}, 1
        while True:
            data = self._get(
                "/notification_runs",
                {"page": page, "page_size": page_size, "sent_after": sent_after},
            )
            runs.update((r["id"], r) for r in data["items"])
            if len(data["items"]) < page_size:
                return list(runs.values())
            page += 1

    def run_items(self, run_id: int, page_size: int = 100) -> list[dict]:
        """Every item of one run. Items arrive locked: no password."""
        items, page = [], 1
        while True:
            data = self._get(
                f"/notification_runs/{int(run_id)}/items", {"page": page, "page_size": page_size}
            )
            items += data["items"]
            if not data["items"] or len(items) >= data["total"]:
                return items
            page += 1

    def dark_web_search(self, query: str, page_size: int = 25) -> dict:
        """The newest dark web posts that mention `query` (by when LeakRadar indexed them: many
        posts have no publish date). {"items": [...], "total": n}. Free."""
        return self._get("/search/dark-web", {"page_size": page_size}, {"query": query})

    def dark_web_post(self, post_id: str) -> dict:
        """One dark web post in full (search results can be truncated). Free."""
        segment = urllib.parse.quote(str(post_id), safe="")
        # real ids hold "/" (sent encoded, LeakRadar keeps it in the id); never a dot segment
        if not segment or any(part in (".", "..") for part in str(post_id).split("/")):
            raise SpendRefused(f"refusing post id {post_id!r}")
        return self._get(f"/search/dark-web/post/{segment}")
