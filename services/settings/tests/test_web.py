import http.client
import json
import re
import threading
from pathlib import Path
from urllib.parse import urlencode

import pytest

from service_settings import web
from service_settings.__main__ import channel_names

ROOT = Path(__file__).resolve().parents[3]
GOOD = "good-token"


class Api:
    def __init__(self, token, log):
        self.token, self.log = token, log
        self.stix_cyber_observable = self.identity = self.tool = self

    def query(self, q, v):
        self.log.append((self.token, q.split()[1].split("(")[0], v))
        if self.token != GOOD:
            return {"errors": [{"message": "auth"}]}
        if "SettingsTerms" in q:
            node = {"id": "t-1", "entity_type": "Text", "representative": {"main": "<b>acme</b>"},
                    "objectLabel": [{"id": "l-w", "value": "hex-watch"},
                                    {"id": "l-s", "value": "alert:soc"}]}  # fmt: skip
            return {"data": {"stixCoreObjects": {"edges": [{"node": node}],
                                                 "pageInfo": {"hasNextPage": False}}}}  # fmt: skip
        if q.split()[1].split("(")[0] == "SettingsLabel":
            return {"data": {"labels": {"edges": [{"node": {"id": "l-w", "value": "hex-watch"}}]}}}
        if "SettingsLabelAdd" in q:
            return {"data": {"labelAdd": {"id": "l-new", "value": v["v"]}}}
        return {"data": {"me": {"name": "analyst"}, "stixCoreObjectEdit": {"x": {"id": "ok"}},
                         "labels": {"edges": []}}}  # fmt: skip

    def create(self, **kw):
        self.log.append((self.token, "create", kw))
        return {"id": "new-1"}


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def server():
    log, clock = [], Clock()
    app = web.App(lambda token: Api(token, log), ["owner", "soc"], "en", 60, clock=clock)
    srv = web.serve(app, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], app, log, clock
    srv.shutdown()


def call(port, method, path, form=None, cookie=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if cookie:
        headers["Cookie"] = cookie
    c.request(method, path, body=urlencode(form or {}, doseq=True), headers=headers)
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read().decode()


def login_form(port):
    """The sign-in form's CSRF token and its cookie, as a browser gets them."""
    _, headers, body = call(port, "GET", "/")
    token = re.search(r'name="csrf" value="([^"]+)"', body).group(1)
    return token, headers["Set-Cookie"].split(";")[0]


def sign_in(port):
    token, cookie = login_form(port)
    status, headers, _ = call(port, "POST", "/login", {"token": GOOD, "csrf": token}, cookie)
    assert status == 303
    cookie = headers["Set-Cookie"].split(";")[0]
    _, _, body = call(port, "GET", "/", cookie=cookie)
    csrf = re.search(r'name="csrf" value="([^"]+)"', body).group(1)
    return cookie, csrf, headers["Set-Cookie"]


def test_a_refused_token_gives_no_session(server):
    port, app, _, _ = server
    token, cookie = login_form(port)
    status, headers, body = call(port, "POST", "/login", {"token": "wrong", "csrf": token}, cookie)
    assert status == 401 and "hex703_settings=" not in headers.get("Set-Cookie", "")
    assert not app.sessions
    assert "did not accept" in body


def test_session_cookie_is_httponly_strict_and_holds_no_token(server):
    port, _, _, _ = server
    cookie, _, raw = sign_in(port)
    assert "HttpOnly" in raw and "SameSite=Strict" in raw and GOOD not in raw


def test_the_page_acts_with_the_users_own_token(server):
    port, _, log, _ = server
    cookie, csrf, _ = sign_in(port)
    call(port, "POST", "/term", {"csrf": csrf, "id": "t-1", "alert": ["owner"],
                                 "severity": ["high"]}, cookie)  # fmt: skip
    assert log and all(token == GOOD for token, _, _ in log)
    adds = [v["to"] for _, name, v in log if name == "SettingsRefAdd"]
    deletes = [v["to"] for _, name, v in log if name == "SettingsRefDelete"]
    assert deletes == ["l-s"] and len(adds) == 2  # alert:owner and severity:high added


def test_forms_without_the_csrf_token_are_refused(server):
    port, _, log, _ = server
    cookie, _, _ = sign_in(port)
    before = len(log)
    status, _, _ = call(port, "POST", "/unwatch", {"id": "t-1", "csrf": "forged"}, cookie)
    assert status == 403 and len(log) == before


def test_terms_are_escaped_and_headers_are_strict(server):
    port, _, _, _ = server
    cookie, _, _ = sign_in(port)
    status, headers, body = call(port, "GET", "/", cookie=cookie)
    assert "<b>acme</b>" not in body and "&lt;b&gt;acme&lt;/b&gt;" in body
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store"


def test_arabic_is_right_to_left(server):
    port, _, _, _ = server
    _, _, body = call(port, "GET", "/?lang=ar")
    assert 'dir="rtl"' in body and 'lang="ar"' in body


def test_sessions_expire(server):
    port, _, _, clock = server
    cookie, _, _ = sign_in(port)
    clock.now += 3601
    _, _, body = call(port, "GET", "/", cookie=cookie)
    assert 'name="token"' in body  # back to sign-in


def test_large_bodies_are_refused(server):
    port, _, _, _ = server
    status, _, _ = call(port, "POST", "/login", {"token": "x" * (web.MAX_BODY + 1)})
    assert status == 413
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.putrequest("POST", "/login")
    c.putheader("Content-Length", "-1")  # would read until the client hangs up
    c.endheaders()
    assert c.getresponse().status == 413


def test_channel_names_from_the_environment():
    env = {"ALERT_CHANNEL_SOC": "telegram:-1", "ALERT_CHANNEL_OWNER": "log:x",
           "ALERT_CHANNEL_EMPTY": " ", "OTHER": "y"}  # fmt: skip
    assert channel_names(env) == ["owner", "soc"]


def test_every_settings_text_exists_in_both_languages():
    src = "".join(p.read_text() for p in (ROOT / "services/settings/src").rglob("*.py"))
    used = set(re.findall(r'"(settings\.[a-z_.]+)"', src))
    en = json.loads((ROOT / "locales/en.json").read_text())
    ar = json.loads((ROOT / "locales/ar.json").read_text(encoding="utf-8"))
    assert used and used <= en.keys() and used <= ar.keys(), sorted(used - en.keys())


def test_an_unexpected_failure_still_answers_with_an_error(server, monkeypatch):
    port, _, _, _ = server
    cookie, csrf, _ = sign_in(port)

    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(web.opencti, "relabel", boom)
    status, _, _ = call(port, "POST", "/term", {"csrf": csrf, "id": "t-1"}, cookie)
    assert status == 303
    _, _, body = call(port, "GET", "/", cookie=cookie)
    assert 'class="err"' in body and "RuntimeError" in body


def test_a_sign_in_posted_from_another_site_is_refused(server):
    port, app, log, _ = server
    status, _, _ = call(port, "POST", "/login", {"token": GOOD})  # no form token, no cookie
    assert status == 403 and not app.sessions and not log


def test_requests_for_another_host_name_are_refused(server):
    port, _, _, _ = server
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("GET", "/", headers={"Host": "evil.example"})
    assert c.getresponse().status == 421


def test_expired_sessions_are_swept_on_any_request(server):
    port, app, _, clock = server
    sign_in(port)
    assert len(app.sessions) == 1
    clock.now += 3601
    call(port, "GET", "/")  # someone else's request, without that cookie
    assert app.sessions == {}  # the expired session and its token are gone


def test_an_object_not_on_the_watchlist_cannot_be_edited(server):
    port, _, log, _ = server
    cookie, csrf, _ = sign_in(port)
    call(port, "POST", "/term", {"csrf": csrf, "id": "some-other-object", "severity": ["high"]},
         cookie)  # fmt: skip
    assert not [n for _, n, _ in log if n in ("SettingsRefAdd", "SettingsRefDelete")]
    _, _, body = call(port, "GET", "/", cookie=cookie)
    assert "not on the watchlist" in body


def test_an_unknown_severity_label_set_by_hand_does_not_break_the_page():
    app = web.App(lambda t: None, ["soc"], "en", 60)
    term = {"id": "1", "kind": "keyword", "value": "x",
            "labels": {"hex-watch": "a", "severity:low": "b"}}  # fmt: skip
    html = web.terms_page(app, {"csrf": "c", "name": "n", "flash": None}, "en", [term])
    assert "sev-medium" in html and 'for="sev-1"' in html
