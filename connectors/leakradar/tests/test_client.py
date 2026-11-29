import http.server
import io
import json
import threading
import urllib.error
import urllib.parse

import pytest

from connector_leakradar import client as client_mod
from connector_leakradar.client import LeakRadarClient, LeakRadarError, SpendRefused

TOKEN = "test-token-not-real"


class FakeAPI:
    """Stands in for urlopen: answers by path, records every request."""

    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, request, timeout):
        self.requests.append(request)
        url = urllib.parse.urlsplit(request.full_url)
        answer = self.routes[url.path]
        if callable(answer):
            answer = answer(dict(urllib.parse.parse_qsl(url.query)))
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())


def runs_page(*runs):
    return {"items": list(runs), "total": len(runs), "page": 1, "page_size": 20}


def items_route(total, page_size):
    def answer(q):
        start = (int(q["page"]) - 1) * page_size
        return {
            "items": [{"n": i} for i in range(start, min(start + page_size, total))],
            "total": total,
            "page": int(q["page"]),
            "page_size": page_size,
        }

    return answer


ROUTES = {
    "/notifications": [{"id": 1, "value": "corp.example", "auto_unlock": False}],
    "/notification_runs": runs_page({"id": 7, "notification_value": "corp.example"}),
    "/notification_runs/7/items": items_route(3, 2),
}


def make(routes=ROUTES, **kw):
    api = FakeAPI(routes)
    return LeakRadarClient(TOKEN, opener=api, **kw), api


def test_every_call_is_a_body_less_get_to_a_free_path():
    c, api = make()
    c.notifications()
    c.notification_runs("2026-11-01T00:00:00Z")
    c.run_items(7, page_size=2)
    assert api.requests
    for r in api.requests:
        path = urllib.parse.urlsplit(r.full_url).path
        assert r.get_method() == "GET" and r.data is None
        assert any(p.fullmatch(path) for p in client_mod.FREE_PATHS)
        assert "unlock" not in r.full_url.lower()


@pytest.mark.parametrize(
    "path",
    [
        "/notification_runs/7/leaks/unlock",
        "/search/advanced/unlock",
        "/search/advanced/unlock/task",
        "/search/combolist/unlock",
        "/search/domain/corp.example/employees",  # takes auto_unlock
        "/search/raw/part",  # takes auto_unlock
        "/raw/download",
        "/notification_runs/7/export",
        "/notification_runs/7/items/../leaks/unlock",
        "/notifications/1",
    ],
)
def test_paths_outside_the_free_list_never_leave_the_client(path):
    c, api = make()
    with pytest.raises(SpendRefused):
        c._get(path)
    assert api.requests == []


@pytest.mark.parametrize("param", ["auto_unlock", "AUTO_UNLOCK", "unlock"])
def test_unlock_parameters_are_refused(param):
    c, api = make()
    with pytest.raises(SpendRefused):
        c._get("/notification_runs", {param: "true"})
    assert api.requests == []


def test_no_spending_call_exists():
    assert not [n for n in dir(LeakRadarClient) if "unlock" in n.lower()]
    assert client_mod.FREE_POSTS == ["/search/dark-web"]  # the only POST: a free search


@pytest.mark.parametrize("path", ["/unlock", "/search/raw", "/notifications", "/search/dark-web/x"])
def test_a_post_anywhere_but_the_dark_web_search_never_leaves_the_client(path):
    c, api = make()
    with pytest.raises(SpendRefused):
        c._get(path, body={"query": "x"})
    assert api.requests == []


def test_dark_web_search_posts_only_the_query():
    c, api = make({"/search/dark-web": {"items": [], "total": 0}})
    assert c.dark_web_search("corp example", page_size=10) == {"items": [], "total": 0}
    (r,) = api.requests
    assert r.get_method() == "POST" and json.loads(r.data) == {"query": "corp example"}
    assert urllib.parse.urlsplit(r.full_url).query == "page_size=10"
    with pytest.raises(SpendRefused):
        c._get("/search/dark-web", body={"query": "x", "auto_unlock": True})


def test_run_id_must_be_an_integer():
    c, api = make()
    with pytest.raises(ValueError):
        c.run_items("7/leaks/unlock")
    assert api.requests == []


def test_run_items_follows_pages():
    c, api = make()
    assert [i["n"] for i in c.run_items(7, page_size=2)] == [0, 1, 2]
    assert len(api.requests) == 2


def test_bad_token_error_does_not_echo_token():
    err = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b'{"detail":"x"}'))
    c, _ = make({"/notifications": err})
    with pytest.raises(LeakRadarError) as e:
        c.notifications()
    assert e.value.status == 401 and TOKEN not in str(e.value)


def test_server_errors_are_retried_then_reported_without_body(monkeypatch):
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)
    body = io.BytesIO(b'{"leak": "jdoe@corp.example:Summer2026!"}')
    c, api = make({"/notifications": urllib.error.HTTPError("u", 503, "x", {}, body)}, retries=3)
    with pytest.raises(LeakRadarError) as e:
        c.notifications()
    assert len(api.requests) == 3
    assert "Summer2026" not in str(e.value) and "503" in str(e.value)


def test_empty_token_is_refused():
    with pytest.raises(LeakRadarError):
        LeakRadarClient("")


def test_notification_runs_asks_since_and_follows_pages():
    pages = {1: [{"id": 3}, {"id": 2}], 2: [{"id": 2}, {"id": 1}], 3: []}  # run 3 arrived mid-read

    def answer(q):
        return {"items": pages[int(q["page"])], "total": 3, "page": int(q["page"]), "page_size": 2}

    c, api = make({"/notification_runs": answer})
    runs = c.notification_runs("2026-11-01T00:00:00Z", page_size=2)
    assert [r["id"] for r in runs] == [3, 2, 1]  # none lost, none twice
    queries = [
        dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r.full_url).query)) for r in api.requests
    ]
    assert [q["sent_after"] for q in queries] == ["2026-11-01T00:00:00Z"] * 3


def test_default_opener_refuses_redirects():
    """A 302 must not be followed: it would skip FREE_PATHS and carry the token elsewhere."""
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append((self.path, self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", "/search/advanced/unlock")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        c = LeakRadarClient(TOKEN, base_url=f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(LeakRadarError) as e:
            c.notifications()
    finally:
        server.shutdown()
    assert e.value.status == 302
    assert [path for path, _ in hits] == ["/notifications"]  # not followed, not retried


def test_notifications_that_are_not_a_list_fail_loudly():
    c, _ = make({"/notifications": {"items": [{"auto_unlock": True}]}})
    with pytest.raises(LeakRadarError):
        c.notifications()


def test_one_full_post_is_a_free_get_with_its_id_encoded():
    c, api = make({"/search/dark-web/post/darkforums%3At%2F1": {"id": "darkforums:t/1"}})
    assert c.dark_web_post("darkforums:t/1") == {"id": "darkforums:t/1"}
    (r,) = api.requests
    assert r.get_method() == "GET" and r.full_url.endswith(
        "/search/dark-web/post/darkforums%3At%2F1"
    )
    for bad in ("", ".", "..", "../unlock", "a/../b"):
        with pytest.raises(SpendRefused):
            c.dark_web_post(bad)
