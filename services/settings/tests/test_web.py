import base64
import http.client
import json
import os
import re
import socket
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import pytest
import requests

from service_settings import __main__ as main
from service_settings import web
from service_settings.__main__ import channel_names

ROOT = Path(__file__).resolve().parents[3]
GOOD = "good-token"
ADMIN = "admin-token"


PASSWORDS = {"analyst@hex.test": "s3cret-pass"}  # a Basic sign-in that OpenCTI accepts
MEMBERS = {
    "search-token": ["HEX703 Search"],
    "reveal-token": ["HEX703 Reveal"],
    "spender-token": ["HEX703 Reveal", "HEX703 Spend"],
    "budget-token": ["HEX703 Budget"],
    "other-token": ["Analysts"],
}  # OpenCTI group members without BYPASS (#195)


def who(auth: str) -> str:
    """The fake OpenCTI's view of an Authorization header: a token, or GOOD for a known login."""
    if auth.startswith("Basic "):
        email, _, password = base64.b64decode(auth[6:]).decode().partition(":")
        return GOOD if PASSWORDS.get(email) == password else "refused"
    return auth.removeprefix("Bearer ")


def taken(bundle):
    """What pycti returns when OpenCTI takes every object: (imported, refused)."""
    return [{"id": o["id"], "type": o["type"]} for o in json.loads(bundle)["objects"]], []


class Api:
    def __init__(self, auth, log):
        self.token, self.log = who(auth), log
        self.stix_cyber_observable = self.identity = self.tool = self.stix2 = self

    def query(self, q, v):
        self.log.append((self.token, q.split()[1].split("(")[0], v))
        if self.token == "down-token":  # OpenCTI not answering at all
            raise requests.ConnectionError("connection refused")
        if self.token not in (GOOD, ADMIN, *MEMBERS):
            return {"errors": [{"message": "auth"}]}
        if self.token in MEMBERS and q.split()[1] == "Me":
            groups = {"edges": [{"node": {"name": g}} for g in MEMBERS[self.token]]}
            me = {"id": self.token, "name": self.token.split("-")[0], "groups": groups,
                  "capabilities": [{"name": "KNOWLEDGE"}]}  # fmt: skip
            return {"data": {"me": me}}
        if self.token == ADMIN and q.split()[1] == "Me":
            return {
                "data": {
                    "me": {"id": "u-boss", "name": "boss", "capabilities": [{"name": "BYPASS"}]}
                }
            }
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
        return {"data": {"me": {"id": "u-analyst", "name": "analyst"},
                         "stixCoreObjectEdit": {"x": {"id": "ok"}},
                         "labels": {"edges": []}}}  # fmt: skip

    import_item = None  # pycti's, swapped by hex_common.stix_import

    def import_bundle_from_json(self, bundle, update=False):
        self.log.append((self.token, "import", json.loads(bundle)))
        return taken(bundle)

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
    app = web.App(lambda auth: Api(auth, log), ["owner", "soc"], "en", 60, clock=clock)
    srv = web.serve(app, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], app, log, clock
    srv.shutdown()


def call(port, method, path, form=None, cookie=None, **more):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Content-Type": "application/x-www-form-urlencoded"} | more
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


def sign_in(port, user=GOOD):
    token, cookie = login_form(port)
    status, headers, _ = call(port, "POST", "/login", {"token": user, "csrf": token}, cookie)
    assert status == 303
    cookie = headers["Set-Cookie"].split(";")[0]
    _, _, body = call(port, "GET", "/watchlist", cookie=cookie)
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
    status, headers, body = call(port, "GET", "/watchlist", cookie=cookie)
    assert "<b>acme</b>" not in body and "&lt;b&gt;acme&lt;/b&gt;" in body
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store"


def test_arabic_is_right_to_left(server):
    port, _, _, _ = server
    _, _, body = call(port, "GET", "/?lang=ar")
    assert 'dir="rtl"' in body and 'lang="ar"' in body


def test_health_is_the_first_tab_and_the_first_page(server):
    port, _, _, _ = server
    token, cookie = login_form(port)
    _, headers, _ = call(port, "POST", "/login", {"token": GOOD, "csrf": token}, cookie)
    assert headers["Location"] == "/health"
    cookie = headers["Set-Cookie"].split(";")[0]
    status, headers, _ = call(port, "GET", "/?lang=ar", cookie=cookie)
    assert status == 303 and headers["Location"] == "/health"
    assert headers["Set-Cookie"].startswith("hex703_lang=ar;")  # a language asked for there stays
    body = call(port, "GET", "/health", cookie=cookie)[2]
    tabs = re.findall(r'<a href="(/\w+)"( class="on")?', body.split('class="tabs">')[1])
    assert tabs[:2] == [("/health", ' class="on"'), ("/watchlist", "")]
    _, headers, _ = call(port, "POST", "/add", {"csrf": "x"}, cookie)
    body = call(port, "GET", "/watchlist", cookie=cookie)[2]
    assert 'href="/watchlist" class="on"' in body
    assert call(port, "GET", "/")[0] == 200  # not signed in: the sign-in form


def test_the_nav_puts_the_admin_tabs_in_their_own_group():
    def groups(roles):
        s = {"name": "n", "csrf": "c", "roles": frozenset(roles)}
        nav = re.findall(r'<nav class="tabs">(.*?)</nav>', web.page("en", "t", "", s, "/health"))[0]
        pills = re.findall(r'class="pill">(.*?)</div>', nav)
        return [re.findall(r'href="(/\w+)"', g) for g in pills]

    admin = {"admin", "search", "reveal"}
    assert groups(admin) == [["/health", "/watchlist", "/search", "/logins"],
                             ["/backups", "/upgrade", "/setup"]]  # fmt: skip
    assert groups({"search"}) == [["/health", "/watchlist", "/search"]]  # no empty admin group


def test_sessions_expire(server):
    port, _, _, clock = server
    cookie, _, _ = sign_in(port)
    clock.now += 3601
    _, _, body = call(port, "GET", "/watchlist", cookie=cookie)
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
    _, _, body = call(port, "GET", "/watchlist", cookie=cookie)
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
    _, _, body = call(port, "GET", "/watchlist", cookie=cookie)
    assert "not on the watchlist" in body


def test_an_unknown_severity_label_set_by_hand_does_not_break_the_page():
    app = web.App(lambda t: None, ["soc"], "en", 60)
    term = {"id": "1", "kind": "keyword", "value": "x",
            "labels": {"hex-watch": "a", "severity:low": "b"}}  # fmt: skip
    html = web.terms_page(app, {"csrf": "c", "name": "n", "flash": None}, "en", [term])
    assert "sev-medium" in html and 'for="sev-1"' in html


def test_the_watchlist_tab_heads_with_the_terms_and_puts_adding_beside_them():  # #287
    app = web.App(lambda t: None, ["soc"], "en", 60)
    sess = {"csrf": "c", "name": "n", "flash": None}
    terms = [
        {"id": "1", "kind": "keyword", "value": "x", "labels": {"hex-watch": "", "alert:soc": ""}},
        {"id": "2", "kind": "keyword", "value": "y", "labels": {"hex-watch": "a"}},
    ]
    html = web.terms_page(app, sess, "en", terms)
    assert 'class="headline good">Terms watched: 2. With alerts: 1.' in html
    split = html.split('class="split"')[1]
    col = split.index('class="col"')
    assert split.index('class="term-value">x') < col < split.index('action="/add"')
    assert 'class="headline unknown">The watchlist is empty.' in web.terms_page(app, sess, "en", [])


def test_the_search_tab_heads_with_the_result_and_puts_the_search_beside_the_posts():  # #287
    sess, acme = {"csrf": "c", "name": "n", "flash": None}, web.leakradar.Search("acme")
    html = web.search_page(sess, "en", None, None)
    assert 'class="headline unknown">Search LeakRadar' in html and 'class="split"' not in html
    found = {"total": 40, "items": [{"id": "p1", "title": "acme dump"}]}
    html = web.search_page(sess, "en", acme, found, points=7)
    head = html.split('class="page-head"')[1].split('class="split"')[0]
    assert 'class="headline good">40 dark web posts mention acme' in head
    assert 'action="/search/save"' in head and "Points left: 7" in head
    split = html.split('class="split"')[1]
    assert split.index("acme dump") < split.index('class="col"') < split.index('action="/search"')
    html = web.search_page(sess, "en", acme, {"items": []})
    assert 'class="headline unknown">No dark web posts mention acme.' in html
    assert 'class="headline bad">down' in web.search_page(sess, "en", acme, None, error="down")


def health_server(tmp_path, state, now=1000.0):
    path = tmp_path / "health.json"
    if state is not None:
        path.write_text(json.dumps(state))
    app = web.App(lambda auth: Api(auth, []), [], "en", 60, health_file=str(path),
                  wall=lambda: now)  # fmt: skip
    srv = web.serve(app, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_health_tab_shows_groups_problems_codes_and_recoveries(tmp_path):
    state = {"checked": 990.0, "interval": 60, "problems": [
        {"key": "connector:CVE", "text": "health.connector.inactive", "values": {"name": "<CVE>"},
         "severity": "high", "code": "H-S2", "since": 900.0},
        {"key": "opencti", "text": "health.unknown.text", "values": {}, "severity": "critical",
         "code": None, "since": 990.0}],
        "recovered": [{"key": "elastic:disk", "text": "health.elastic.disk",
                       "values": {"used": "91"}, "code": "C-S1", "at": 500.0}]}  # fmt: skip
    srv = health_server(tmp_path, state)
    port = srv.server_address[1]
    try:
        cookie, _, _ = sign_in(port)
        status, _, body = call(port, "GET", "/health", cookie=cookie)
    finally:
        srv.shutdown()
    assert status == 200
    assert "H-S2" in body and "connector \u2068&lt;CVE&gt;\u2069 is not active" in body  # escaped
    assert "not alerted yet" in body and "opencti" in body  # unknown text: its key, no crash
    assert "C-S1" in body and "Elasticsearch data disk is \u206891\u2069% full" in body
    cards = re.findall(r'class="card status (\w+)".*?status-name">([^<]+)<', body)
    assert dict((n, c) for c, n in cards) == {
        "Containers": "good", "Connectors": "bad", "Queues": "bad",  # OpenCTI not answering
        "Elasticsearch": "good", "Disk": "good",
        "Backup": "unknown", "Alerts not sent": "unknown"}  # fmt: skip
    assert "Problems: 1" in body and "Not answering" in body
    assert "may have stopped" not in body


def test_health_tab_without_a_report_or_with_an_old_one(tmp_path):
    srv = health_server(tmp_path, None)
    port = srv.server_address[1]
    try:
        cookie, _, _ = sign_in(port)
        assert "has not reported yet" in call(port, "GET", "/health", cookie=cookie)[2]
    finally:
        srv.shutdown()
    old = {"checked": 100.0, "interval": 60, "problems": [], "recovered": []}
    srv = health_server(tmp_path, old, now=100.0 + 4 * 60)
    port = srv.server_address[1]
    try:
        cookie, _, _ = sign_in(port)
        body = call(port, "GET", "/health", cookie=cookie)[2]
    finally:
        srv.shutdown()
    assert "may have stopped" in body and "No open problems." not in body
    assert body.count('class="card status unknown"') == 7  # nobody looked: not good (#185)
    assert "status good" not in body


def health_body(tmp_path, state, now=1000.0):
    srv = health_server(tmp_path, {"interval": 60, "problems": [], "recovered": []} | state, now)
    try:
        cookie, _, _ = sign_in(srv.server_address[1])
        status, _, body = call(srv.server_address[1], "GET", "/health", cookie=cookie)
    finally:
        srv.shutdown()
    assert status == 200
    return body


PARTS = {
    "containers": [
        {"name": "hex703-<x>-1", "state": "running", "status": "Up 2 hours (<b>)"},
        {"name": "hex703-redis-1", "state": "exited", "status": "Exited (137)"},
    ],
    "connectors": [
        {"name": "[FEED] busy", "active": False, "built_in": True, "queue": 3},
        {"name": "[FEED] idle", "active": False, "built_in": True, "queue": 0},
        {"name": "CVE", "active": True, "built_in": False, "queue": 12},
        {"name": "KEV", "active": True, "built_in": False, "queue": 0},
        {"name": "OTX", "active": False, "built_in": False, "queue": 0},
    ],
    "disk": 40.0,
}


def plain(text):
    return text.replace("\u2068", "").replace("\u2069", "")


def health_rows(body):
    """(class, name, text, state) of each listed part, HTML as it stands."""
    return [r[:4] for r in health_boxes(body)]


def health_boxes(body):
    """(class, name, text, state, what it does) of each tile."""
    found = r'<li class="box (\w+)" tabindex="0"><span class="dot" aria-hidden="true"></span>'
    found += r'<span class="box-name">(.*?)</span><span class="box-note">(.*?)</span>'
    found += r'<span class="state">(.*?)</span><span class="tip" role="tooltip">(.*?)</span></li>'
    return re.findall(found, plain(body))


def problem(key):
    return {"key": key, "text": "x", "values": {}, "since": 1.0}


def test_health_tab_lists_every_container_and_connector(tmp_path):
    state = {"checked": 990.0, "parts": PARTS, "problems": [
        problem("container:hex703-redis-1"), problem("queue:CVE"), problem("connector:OTX"),
        problem("connector:CVE")]}  # fmt: skip
    assert health_rows(health_body(tmp_path, state)) == [
        ("bad", "redis", "Exited (137)", "Problem"),  # OpenCTI and its stores come first
        ("good", "&lt;x&gt;", "Up 2 hours (&lt;b&gt;)", "OK"),
        ("good", "[FEED] busy", "3 messages waiting", "OK"),  # an idle one is not listed
        ("bad", "CVE", "12 messages waiting", "Problem"),
        ("good", "KEV", "0 messages waiting", "OK"),
        ("bad", "OTX", "0 messages waiting", "Problem"),
    ]


def test_a_stuck_connector_run_marks_its_tile_and_the_connectors_group(tmp_path):  # #307
    body = health_body(
        tmp_path, {"checked": 990.0, "parts": PARTS, "problems": [problem("run:KEV")]}
    )
    assert ("bad", "KEV", "0 messages waiting", "Problem") in health_rows(body)
    assert (
        '<div class="card status bad"><span class="dot"></span><div>'
        '<div class="status-name">Connectors</div><div class="status-text">Problems: 1'
    ) in body


def test_each_tile_says_what_it_is_for_grouped_by_role(tmp_path):
    names = [
        "hex703-opencti-1",
        "hex703-worker-1",
        "hex703-worker-2",
        "hex703-connector-kev-1",
        "hex703-settings-1",
        "hex703-newthing-1",
    ]
    parts = {"containers": [{"name": n, "status": "Up"} for n in names], "disk": 1.0,
             "connectors": [{"name": "VirusTotal", "built_in": False, "queue": 0},
                            {"name": "Someone's feed", "built_in": False, "queue": 0}]}  # fmt: skip
    body = health_body(tmp_path, {"checked": 990.0, "parts": parts})
    tips = {b[1]: b[4] for b in health_boxes(body)}
    assert tips["opencti"].startswith("OpenCTI itself") and tips["worker-2"] == tips["worker-1"]
    assert tips["kev"].startswith("Marks vulnerabilities that CISA")  # its group says connector
    assert tips["newthing"] == "Part of the HEX703 stack."  # not described in this version
    assert tips["VirusTotal"].startswith("Looks up files") and tips[
        "Someone&#x27;s feed"
    ].startswith("A connector")
    containers = plain(body).split("<h2>Containers")[1].split("<h2>Connectors")[0]
    marks = ("OpenCTI and its data stores", "worker-2", "Connectors: data coming in",
             ">kev<", "HEX703 add-ons", "newthing")  # fmt: skip
    order = [containers.index(x) for x in marks]
    assert order == sorted(order)
    assert web.t("dash.what.opencti", "ar") in web._parts(parts, set(), "ar", False)


def test_health_tab_shows_a_part_that_was_not_read_as_unknown(tmp_path):
    parts = {"containers": None, "connectors": PARTS["connectors"], "disk": None}
    body = health_body(tmp_path, {"checked": 990.0, "parts": parts})
    assert "Unknown: not checked" in body and len(health_rows(body)) == 4
    none = {"containers": [], "connectors": [], "disk": 1.0}  # read, and there are none
    listed = health_body(tmp_path, {"checked": 990.0, "parts": none}).split("<h2>Containers")[1]
    assert "Unknown" not in listed
    rows = health_rows(health_body(tmp_path, {"checked": 100.0, "parts": PARTS}))
    assert {(r[0], r[3]) for r in rows} == {("unknown", "Unknown")} and len(rows) == 6  # stale


def test_health_tab_says_at_a_glance_whether_it_works(tmp_path):
    def hero(**state):
        body = plain(health_body(tmp_path, {"checked": 990.0} | state))
        look = r'class="hero (\w+)".*?hero-title">(.*?)<.*?hero-text">(.*?)<'
        return re.search(look, body, re.S).groups()

    assert hero()[:2] == ("good", "Everything works")
    state, title, text = hero(problems=[problem("elastic:disk"), problem("<b>")])
    assert (state, title, text) == ("bad", "Open problems: 2", "elastic:disk; &lt;b&gt;")
    state, title, text = hero(checked=100.0, problems=[problem("elastic:disk")])
    assert state == "unknown" and title == "State unknown" and "may have stopped" in text


def test_health_tab_loads_itself_again_unless_asked_not_to(tmp_path):
    srv = health_server(tmp_path, {"checked": 990.0, "interval": 60})
    port = srv.server_address[1]
    try:
        cookie, _, _ = sign_in(port)
        again = '<meta http-equiv="refresh" content="60;url=/health">'
        body = call(port, "GET", "/health", cookie=cookie)[2]
        assert again in body and 'href="/health?still=1"' in body
        body = call(port, "GET", "/health?still=1", cookie=cookie)[2]
        assert again not in body and 'href="/health"' in body
        assert 'href="?lang=ar&amp;still=1"' in body  # the language link keeps it
        assert again in call(port, "GET", "/health?lang=ar", cookie=cookie)[2]
        assert again not in call(port, "GET", "/watchlist", cookie=cookie)[2]
    finally:
        srv.shutdown()


def test_health_tab_has_every_part_of_the_dashboard(tmp_path):
    parts = {"containers": [{"name": "hex703-x-1", "state": "running", "status": "Up", "cpu": 1.0,
                             "mem": 5}], "connectors": [], "disk": 1.0}  # fmt: skip
    body = health_body(tmp_path, {"checked": 990.0, "parts": parts})
    order = ['class="hero ', 'class="gauges"', 'class="tiles"', 'class="pair"', "Open problems",
             "Recent recoveries", "Last 7 days", "Last 24 hours", 'class="charts"',
             "Details", 'class="statuses"']  # fmt: skip
    body = body.split("</style>")[1]
    places = [body.index(x) for x in order]
    assert places == sorted(places)
    usage = body.rindex('class="pair"')  # the second pair: memory and CPU per container
    assert body.count('class="pair"') == 2 and places[-3] < usage < places[-2]
    assert body.count("card gauge") == 3 and body.count("card tile") == 4
    assert body.count("card chart") == 4 and body.count('class="strip"') == 7


@pytest.mark.parametrize("odd", [10**400, 1.7e308, -5])
def test_one_odd_number_never_hides_the_open_problems(tmp_path, odd):
    parts = {"containers": [], "connectors": [{"name": "x", "built_in": False, "queue": odd}],
             "disk": odd, "waiting": odd, "host": {"cpu": odd, "mem_total": odd, "up": odd},
             "backup": {"at": odd, "bytes": odd, "seconds": odd, "kept": odd}}  # fmt: skip
    history = [{"at": 900.0, "queue": odd, "disk": odd, "cpu": odd}, {"at": odd, "queue": 1}]
    body = health_body(tmp_path, {"checked": 990.0, "parts": parts, "history": history,
                                  "hours": [{"at": odd, "bad": []}],
                                  "problems": [problem("elastic:disk")]})  # fmt: skip
    assert "has not reported yet" not in body and "Open problems: " in body
    assert "card gauge" in body and "card tile" in body and "card chart" in body


def test_the_sign_in_page_keeps_its_logo():
    css = web.CSS
    assert not re.search(r"(^|[},\s])\.mark[ {.]", css.replace(".hero .mark", "").replace(
        ".login .mark", ""))  # fmt: skip


def test_health_tab_backup_and_unsent_alerts_have_their_own_cards(tmp_path):
    parts = {"containers": [], "connectors": [], "disk": 1.0, "waiting": 0,
             "backup": {"at": 900.0, "bytes": 5, "seconds": 2, "kept": 7}}  # fmt: skip

    body = health_body(tmp_path, {"checked": 990.0, "parts": parts})
    states = re.findall(r'class="card status (\w+)".*?status-name">([^<]+)<', body)
    assert ("good", "Backup") in states and ("good", "Alerts not sent") in states
    both = [problem("backup"), problem("outbox")]
    body = health_body(tmp_path, {"checked": 990.0, "parts": parts, "problems": both})
    states = re.findall(r'class="card status (\w+)".*?status-name">([^<]+)<', body)
    assert ("bad", "Backup") in states and ("bad", "Alerts not sent") in states


@pytest.mark.parametrize("bad", [
    {"parts": {"disk": 1.0}}, {"parts": ["x"]}, {"parts": 5}, {"hours": [1]},
    {"hours": 5},
    {"hours": [{"at": 1}]}, {"parts": {"host": 5}}, {"parts": {"backup": 5}},
    {"parts": {"containers": [{"name": 5, "state": 1, "status": 1}], "connectors": []}},
    {"parts": {"host": {"cpu": 10**400, "mem": "x", "up": True}}},
    {"parts": {"containers": [1], "connectors": []}},
    {"parts": {"containers": [], "connectors": [{"name": "x", "built_in": False}]}},
    {"history": {"at": 1}}, {"history": [{"at": 990.0}]},
    {"history": [{"at": None, "queue": 1, "disk": 1}]},
    {"history": [{"at": 990.0, "queue": "x", "disk": 1}]},
])  # fmt: skip
def test_a_list_or_history_of_another_shape_never_hides_the_open_problems(tmp_path, bad):
    body = health_body(tmp_path, {"checked": 990.0, "problems": [problem("elastic:disk")]} | bad)
    assert "has not reported yet" not in body
    assert "Problems: 1" in body and '<span class="what">elastic:disk</span>' in body


def test_cookies_are_secure_only_when_the_proxy_says_https():
    app = web.App(lambda auth: Api(auth, []), [], "en", 60)
    srv = web.serve(app, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def cookies_of(proto):
        """What the sign-in form, the sign-in, a language change and the sign-out set."""
        more = {"X-Forwarded-Proto": proto} if proto else {}
        _, form, body = call(port, "GET", "/", **more)
        csrf = re.search(r'name="csrf" value="([^"]+)"', body).group(1)
        got = [form["Set-Cookie"]]
        cookie = form["Set-Cookie"].split(";")[0]
        _, done, _ = call(port, "POST", "/login", {"token": GOOD, "csrf": csrf}, cookie, **more)
        got.append(done["Set-Cookie"])
        cookie = done["Set-Cookie"].split(";")[0]
        _, asked, body = call(port, "GET", "/watchlist?lang=ar", cookie=cookie, **more)
        got.append(asked["Set-Cookie"])
        csrf = re.search(r'name="csrf" value="([^"]+)"', body).group(1)
        _, out, _ = call(port, "POST", "/logout", {"csrf": csrf}, cookie, **more)
        return [*got, out["Set-Cookie"]]

    try:
        plain, secure = cookies_of(None), cookies_of("https")
        assert [c.split("=")[0] for c in plain] == [c.split("=")[0] for c in secure]
        assert len(plain) == 4 and not any("Secure" in c for c in plain + cookies_of("http"))
        assert all(c.endswith("; Secure") for c in secure)
    finally:
        srv.shutdown()


def test_only_the_listed_host_names_are_answered(monkeypatch):
    monkeypatch.setenv("SETTINGS_HOSTS", "127.0.0.1,localhost,HEX703.example.org")
    made = []

    class Stop(Exception):
        pass

    def serve(app, *_):
        made.append(app)
        raise Stop

    monkeypatch.setattr(main.web, "serve", serve)
    with pytest.raises(Stop):
        main.main()
    monkeypatch.undo()
    srv = web.serve(made[0], "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        for host in (
            "127.0.0.1",
            "localhost:28090",
            "hex703.example.org:8444",
            "hex703.EXAMPLE.org",
        ):
            assert call(port, "GET", "/", Host=host)[0] == 200, host
        for host in ("evil.example.org", "x.hex703.example.org", "example.org", "", "192.0.2.7"):
            assert call(port, "GET", "/", Host=host)[0] == 421, host
    finally:
        srv.shutdown()


@pytest.mark.parametrize(("value", "names"), [
    ("127.0.0.1,localhost", ["127.0.0.1", "localhost"]),
    (" LocalHost ,, hex703.example.org,", ["localhost", "hex703.example.org"]),
])  # fmt: skip
def test_the_host_names_never_include_an_empty_one(value, names):
    assert main.host_names(value) == names
    with pytest.raises(main.settings.SettingsError):
        main.host_names(" , ")


def test_health_tab_needs_a_sign_in(tmp_path):
    srv = health_server(tmp_path, {"checked": 1, "interval": 60, "problems": [], "recovered": []})
    try:
        body = call(srv.server_address[1], "GET", "/health")[2]
    finally:
        srv.shutdown()
    assert 'name="token"' in body and "Containers" not in body


def test_a_health_file_of_another_shape_does_not_break_the_page(tmp_path):
    srv = health_server(tmp_path, {"checked": "x", "problems": [{"no": "key"}]})
    port = srv.server_address[1]
    try:
        cookie, _, _ = sign_in(port)
        status, _, body = call(port, "GET", "/health", cookie=cookie)
    finally:
        srv.shutdown()
    assert status == 200 and "has not reported yet" in body


BOT = "123456789:" + "B" * 35


@pytest.fixture
def setup_server(tmp_path, monkeypatch):
    chans, bot = tmp_path / "alert-channels.env", tmp_path / "bot"
    chans.write_text("# who gets alerts\nALERT_CHANNEL_OWNER=log:owner\n")
    bot.write_text("CHANGE_ME\n")
    restarted = []
    monkeypatch.setattr(web.setup, "restart", lambda url, name: restarted.append((url, name)))
    cfg = {"channels": str(chans), "bot": str(bot), "restart_url": "http://proxy",
           "containers": {"alerting": "hex703-alerting-1", "monitor": "hex703-monitor-1"},
           "alert_lang": "en", "leakradar": str(tmp_path / "leakradar_token"),
           "state": str(tmp_path), "upgrade": str(tmp_path / "upgrade"),
           "backup": str(tmp_path / "backup")}  # fmt: skip
    for job in ("upgrade", "backup"):
        (tmp_path / job / "request").mkdir(parents=True)
        (tmp_path / job / "state").mkdir()
    app = web.App(lambda auth: Api(auth, []), [], "en", 60, setup=cfg)
    srv = web.serve(app, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], chans, bot, restarted
    srv.shutdown()


def audit(state):
    return [json.loads(x) for x in (state / "audit.jsonl").read_text().splitlines()]


def test_only_admins_see_and_use_setup(setup_server):
    port, chans, bot, restarted = setup_server
    cookie, csrf, _ = sign_in(port)  # an analyst, no BYPASS
    _, _, home = call(port, "GET", "/watchlist", cookie=cookie)
    assert 'href="/setup"' not in home
    assert call(port, "GET", "/setup", cookie=cookie)[0] == 404
    for path, form in [
        ("/setup/channel", {"name": "soc", "destinations": "log:x"}),
        ("/setup/bot", {"bot": BOT}),
        ("/setup/restart", {"service": "alerting"}),
    ]:
        assert call(port, "POST", path, {"csrf": csrf, **form}, cookie)[0] == 403
    assert "soc" not in chans.read_text() and "CHANGE_ME" in bot.read_text() and not restarted


def test_an_admin_sets_channels_replaces_the_bot_and_restarts(setup_server, caplog):
    port, chans, bot, restarted = setup_server
    cookie, _, _ = sign_in(port, ADMIN)
    _, _, home = call(port, "GET", "/watchlist", cookie=cookie)
    csrf = re.search(r'name="csrf" value="([^"]+)"', home).group(1)
    assert 'href="/setup"' in home and "owner" in home  # channel toggles come from the file
    page = call(port, "GET", "/setup", cookie=cookie)[2]  # #287: channels wide, bot and test beside
    split = page.split('class="split"')[1].split("<h2>Restart</h2>")[0]
    assert "Alert channels" in split.split('class="col"')[0]
    assert "Alert bot" in split.split('class="col"')[1] and "Test message" in split

    def post(path, **form):
        status, headers, _ = call(port, "POST", path, {"csrf": csrf, **form}, cookie)
        assert status == 303 and headers["Location"] == "/setup"
        return call(port, "GET", "/setup", cookie=cookie)[2]

    page = post("/setup/channel", name="SOC", destinations="telegram:-100123, log:soc", op="save")
    assert "Channel soc saved" in page
    assert "ALERT_CHANNEL_SOC=telegram:-100123,log:soc" in chans.read_text()
    assert "# who gets alerts" in chans.read_text()
    page = post("/setup/channel", name="soc", destinations="telegram:1\nX=2", op="save")
    assert "Destinations are kind:address" in page and "X=2" not in chans.read_text()
    page = post("/setup/channel", name="owner", op="delete")
    assert "ALERT_CHANNEL_OWNER" not in chans.read_text()
    assert "No token" in page
    with caplog.at_level("INFO"):
        page = post("/setup/bot", bot=BOT)
    assert bot.read_text() == BOT + "\n" and "Token set" in page
    assert BOT not in page and BOT not in caplog.text  # never shown, never logged
    assert "alert bot token replaced" in caplog.text
    post("/setup/restart", service="monitor")
    assert restarted == [("http://proxy", "hex703-monitor-1")]
    page = post("/setup/restart", service="opencti")  # not one of the two
    assert len(restarted) == 1


def test_setup_forms_need_the_csrf_token(setup_server):
    port, chans, _, _ = setup_server
    cookie, _, _ = sign_in(port, ADMIN)
    status, _, _ = call(port, "POST", "/setup/channel", {"name": "soc", "destinations": "log:x",
                                                         "csrf": "wrong"}, cookie)  # fmt: skip
    assert status == 403 and "soc" not in chans.read_text()


def test_a_broken_channels_file_is_reported_not_overwritten(setup_server):
    port, chans, _, _ = setup_server
    chans.write_text("ALERT_CHANNEL_SOC=sms:1\n")
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/setup", cookie=cookie)[2]
    assert "The channels file cannot be used" in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    call(port, "POST", "/setup/channel", {"csrf": csrf, "name": "own", "destinations": "log:x",
                                          "op": "save"}, cookie)  # fmt: skip
    assert chans.read_text() == "ALERT_CHANNEL_SOC=sms:1\n"


def test_sign_in_with_email_and_password(server):
    port, app, log, _ = server
    token, cookie = login_form(port)
    form = {"email": "analyst@hex.test", "password": "s3cret-pass", "csrf": token}
    status, headers, body = call(port, "POST", "/login", form, cookie)
    assert status == 303 and "s3cret-pass" not in body
    assert "s3cret-pass" not in headers["Set-Cookie"]
    [s] = app.sessions.values()
    assert s["name"] == "analyst" and log and all(who_ == GOOD for who_, _, _ in log)


def test_a_wrong_password_gives_no_session(server):
    port, app, _, _ = server
    token, cookie = login_form(port)
    form = {"email": "analyst@hex.test", "password": "wrong", "csrf": token}
    status, _, body = call(port, "POST", "/login", form, cookie)
    assert status == 401 and app.sessions == {} and "did not accept" in body
    assert "wrong" not in body.replace("wrong-", "")  # the password is not echoed back


def test_half_filled_sign_in_forms_are_refused(server):
    port, app, log, _ = server
    for form in ({"email": "analyst@hex.test"}, {"password": "s3cret-pass"},
                 {"password": "s3cret-pass", "token": GOOD}, {}):  # fmt: skip
        token, cookie = login_form(port)
        status, _, _ = call(port, "POST", "/login", {**form, "csrf": token}, cookie)
        assert status == 401
    assert app.sessions == {} and log == []  # refused before any call to OpenCTI


def test_login_page_offers_password_and_token():
    body = web.login_page("en", "x")
    assert 'name="email"' in body and 'autocomplete="current-password"' in body
    assert "<details>" in body and 'name="token"' in body


def test_make_api_sends_the_users_authorization_and_nothing_else():
    from service_settings.__main__ import make_api

    api = make_api("http://127.0.0.1:9", "Basic YTpi")
    assert api.request_headers["Authorization"] == "Basic YTpi"
    with pytest.raises(ValueError):
        make_api("http://127.0.0.1:9", "Bearer abc;X-Forwarded-For:1.2.3.4")


def test_a_password_keeps_its_spaces(server):
    port, app, _, _ = server
    PASSWORDS["spaced@hex.test"] = " pass with spaces "
    token, cookie = login_form(port)
    form = {"email": " spaced@hex.test ", "password": " pass with spaces ", "csrf": token}
    status, _, _ = call(port, "POST", "/login", form, cookie)
    assert status == 303 and len(app.sessions) == 1


def test_every_sign_in_field_is_styled():
    from service_settings.style import CSS

    kinds = set(re.findall(r'<input [^>]*type="(\w+)"', web.login_page("en", "x"))) - {"hidden"}
    assert kinds and all(f"input[type={k}]" in CSS for k in kinds)


def test_an_admin_switches_a_leakradar_monitor_and_replaces_the_key(setup_server, monkeypatch,
                                                                     caplog):  # fmt: skip
    port, chans, _, _ = setup_server
    cookie, _, _ = sign_in(port, ADMIN)
    assert "No key" in call(port, "GET", "/setup", cookie=cookie)[2]  # file not made yet
    key_file = chans.parent / "leakradar_token"
    key_file.write_text("lr_old_key_not_real_0123456789abc\n")
    calls = []
    monitors = [{"id": 14914, "label": "corp domain", "type": "domain", "dataset": "stealer_logs",
                 "is_active": False, "auto_unlock": True}]  # fmt: skip
    monkeypatch.setattr(web.leakradar, "monitors", lambda key: monitors)
    monkeypatch.setattr(web.leakradar, "points", lambda key: 1234)
    monkeypatch.setattr(web.leakradar, "set_active",
                        lambda key, mid, on: calls.append((key, mid, on)))  # fmt: skip
    page = call(port, "GET", "/setup", cookie=cookie)[2]
    assert "corp domain" in page and "Points left: 1234" in page and "Key set" in page
    assert "Auto unlock on" in page and "lr_old_key" not in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    form = {"csrf": csrf, "id": "14914", "name": "corp domain", "on": "1"}
    new = "lr_new_key_not_real_0123456789abc"
    with caplog.at_level("INFO"):
        assert call(port, "POST", "/setup/leakradar/monitor", form, cookie)[0] == 303
        call(port, "POST", "/setup/leakradar/key", {"csrf": csrf, "key": new}, cookie)
    assert calls == [("lr_old_key_not_real_0123456789abc", "14914", True)]
    assert key_file.read_text() == new + "\n"
    page = call(port, "GET", "/setup", cookie=cookie)[2]
    assert "LeakRadar key replaced" in page
    assert new not in page and new not in caplog.text
    assert "LeakRadar monitor 14914 switched on" in caplog.text


def test_an_analyst_cannot_switch_leakradar_monitors(setup_server, monkeypatch):
    port, chans, _, _ = setup_server
    (chans.parent / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")
    calls = []
    monkeypatch.setattr(web.leakradar, "set_active", lambda *a: calls.append(a))
    cookie, csrf, _ = sign_in(port)
    form = {"csrf": csrf, "id": "14914", "name": "x", "on": "1"}
    assert call(port, "POST", "/setup/leakradar/monitor", form, cookie)[0] == 403 and not calls


def test_leakradar_unreachable_keeps_the_setup_tab_working(setup_server, monkeypatch):
    port, chans, _, _ = setup_server
    (chans.parent / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")

    def down(key):
        raise web.leakradar.LeakRadarError("LeakRadar GET /notifications: HTTP 503")

    monkeypatch.setattr(web.leakradar, "monitors", down)
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/setup", cookie=cookie)[2]
    assert "LeakRadar cannot be reached" in page and "Alert channels" in page


def test_an_admin_adds_a_dark_web_watch_and_errors_are_shown(setup_server, monkeypatch, caplog):
    port, chans, _, _ = setup_server
    (chans.parent / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")
    monkeypatch.setattr(web.leakradar, "monitors", lambda key: [])
    monkeypatch.setattr(web.leakradar, "points", lambda key: 1)
    added = []
    monkeypatch.setattr(web.leakradar, "add_dark_web_watch", lambda key, term: added.append(term))
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/setup", cookie=cookie)[2]
    assert 'action="/setup/leakradar/watch"' in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    with caplog.at_level("INFO"):
        call(port, "POST", "/setup/leakradar/watch", {"csrf": csrf, "term": " corp "}, cookie)
    assert added == ["corp"] and "Dark web watch added for corp" in call(
        port, "GET", "/setup", cookie=cookie)[2]  # fmt: skip
    assert "LeakRadar dark web watch added: corp" in caplog.text

    def refused(key, term):
        raise web.leakradar.LeakRadarError("LeakRadar POST /notifications: HTTP 422", 422)

    monkeypatch.setattr(web.leakradar, "add_dark_web_watch", refused)
    call(port, "POST", "/setup/leakradar/watch", {"csrf": csrf, "term": "corp"}, cookie)
    assert "HTTP 422" in call(port, "GET", "/setup", cookie=cookie)[2]


POST = {"id": "p_1", "title": "Selling corp access", "author": "seller01",
        "source_name": "Forum A", "content": "jdoe@corp.example:Summer2026! <b>x</b>"}  # fmt: skip


def test_an_admin_reveals_a_full_post_and_it_is_logged(setup_server, monkeypatch, caplog):
    port, chans, _, _ = setup_server
    (chans.parent / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")
    asked = []
    monkeypatch.setattr(web.leakradar, "post", lambda key, pid: asked.append(pid) or POST)
    cookie, _, _ = sign_in(port, ADMIN)
    with caplog.at_level("INFO"):
        status, headers, body = call(port, "GET", "/leakradar/post?id=p_1", cookie=cookie)
    assert status == 200 and asked == ["p_1"]
    assert "Summer2026!" in body and "&lt;b&gt;x&lt;/b&gt;" in body and "seller01" in body
    assert audit(chans.parent)[-1]["action"] == "post.reveal"
    assert "Summer2026" not in caplog.text


def test_reveal_is_admins_only_and_takes_real_post_ids(setup_server, monkeypatch):
    port, chans, _, _ = setup_server
    (chans.parent / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")
    asked = []
    monkeypatch.setattr(
        web.leakradar, "_call", lambda key, m, path, **kw: asked.append(path) or POST
    )
    cookie, _, _ = sign_in(port)  # an analyst
    assert call(port, "GET", "/leakradar/post?id=p_1", cookie=cookie)[0] == 404 and not asked
    admin, _, _ = sign_in(port, ADMIN)
    real = "/leakradar/post?id=" + quote("darkforums:thread/12.html%20", safe="")
    assert call(port, "GET", real, cookie=admin)[0] == 200  # as the connector links it (#153)
    assert asked == ["/search/dark-web/post/darkforums%3Athread%2F12.html%2520"]
    assert call(port, "GET", "/leakradar/post?id=a%20b", cookie=admin)[0] == 404
    assert call(port, "GET", "/leakradar/post", cookie=admin)[0] == 404 and len(asked) == 1


def test_every_setup_field_is_styled_and_forms_are_spaced(setup_server, monkeypatch):
    from service_settings.style import CSS

    port, chans, _, _ = setup_server
    (chans.parent / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")
    monkeypatch.setattr(web.leakradar, "monitors", lambda key: [])
    monkeypatch.setattr(web.leakradar, "points", lambda key: 1)
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/setup", cookie=cookie)[2]
    inputs = re.findall(r"<input [^>]*>", page)
    assert not [i for i in inputs if 'type="' not in i]  # an input without a type is unstyled
    shown = set(re.findall(r'<input [^>]*type="(\w+)"', page)) - {"hidden", "checkbox", "radio"}
    assert shown and all(f"input[type={k}]" in CSS for k in shown)
    assert ".add+.add{margin-top" in CSS


FOUND = {"total": 40, "items": [{"id": "darkforums:t/1", "title": "Selling corp.example access",
         "author": "seller01", "source_name": "Forum A", "source_ref": "http://f.example/t/1?s=x",
         "content": "jdoe@corp.example:Summer2026! <script>x</script>"}]}  # fmt: skip


def search_server(setup_server, monkeypatch):
    port, chans, _, _ = setup_server
    (chans.parent / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")
    asked = []

    def search(key, s, page=1, page_size=25):
        asked.append(s)
        return FOUND

    monkeypatch.setattr(web.leakradar, "dark_web_search", search)
    monkeypatch.setattr(web.leakradar, "dark_web_sources", lambda key: ["Cracked", "Forum A"])
    monkeypatch.setattr(web.leakradar, "points", lambda key: 900)
    return port, asked


def wait_for(cond, seconds=3.0):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        time.sleep(0.05)
    return cond()


def test_an_admin_searches_and_sees_redacted_posts_with_full_post_links(setup_server, monkeypatch):
    port, asked = search_server(setup_server, monkeypatch)
    cookie, _, _ = sign_in(port, ADMIN)
    assert 'href="/search"' in call(port, "GET", "/setup", cookie=cookie)[2]  # the tab
    status, _, body = call(port, "GET", "/search?q=corp.example", cookie=cookie)
    assert status == 200 and [a.query for a in asked] == ["corp.example"]
    assert "costs 0 points" in body and "Points left: 900" in body and "Save 25 posts" in body
    assert 'name="source" value="Forum A"' in body and 'type="date"' in body
    assert "40 dark web posts mention corp.example" in body and "seller01" in body
    assert "Summer2026" not in body and "jdoe@" not in body and "<script>" not in body
    assert 'href="/leakradar/post?id=darkforums%3At%2F1"' in body and "s=x" not in body
    assert 'action="/search/save"' in body
    assert call(port, "GET", "/search", cookie=cookie)[0] == 200 and len(asked) == 1  # no query
    url = "/search?q=syria&field=title&from=2026-01-01&to=2026-11-30&sort=published&count=all"
    call(port, "GET", url + "&source=Cracked", cookie=cookie)
    assert asked[-1] == web.leakradar.Search("syria", "title", "2026-01-01", "2026-11-30",
                                             ("Cracked",), "published", "all")  # fmt: skip
    bad = call(port, "GET", "/search?q=syria&field=everything", cookie=cookie)[2]
    assert "One of the search options is not valid." in bad and len(asked) == 2


def test_search_and_save_are_for_admins_only(setup_server, monkeypatch):
    port, asked = search_server(setup_server, monkeypatch)
    cookie, csrf, _ = sign_in(port)  # an analyst
    assert 'href="/search"' not in call(port, "GET", "/watchlist", cookie=cookie)[2]
    assert call(port, "GET", "/search?q=corp", cookie=cookie)[0] == 404
    assert call(port, "POST", "/search/save", {"csrf": csrf, "q": "corp"}, cookie)[0] == 403
    assert asked == []


def test_save_stores_the_word_and_one_report_as_the_signed_in_user(setup_server, monkeypatch,
                                                                    caplog):  # fmt: skip
    port, asked = search_server(setup_server, monkeypatch)
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/search?q=corp.example", cookie=cookie)[2]
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    with caplog.at_level("INFO"):
        status, headers, _ = call(port, "POST", "/search/save",
                                  {"csrf": csrf, "q": "corp.example"}, cookie)  # fmt: skip
        assert status == 303 and headers["Location"] == "/search?q=corp.example"
        assert wait_for(lambda: "1 of 25 posts, 0 objects not taken" in caplog.text)
    assert "Saved to OpenCTI: 1 posts about corp.example" in call(
        port, "GET", "/search?q=corp.example", cookie=cookie)[2]  # fmt: skip


def test_a_save_shows_its_real_total_at_once_and_the_tab_follows_it_by_itself(  # #183
    setup_server, monkeypatch
):
    port, _ = search_server(setup_server, monkeypatch)
    go = threading.Event()

    def save(api, key, search, reveal, job, keep_going, plan=None):
        assert plan is not None and job["total"] == plan[1] == 25  # known before the work
        go.wait(10)
        job["done"] = 25

    monkeypatch.setattr(web, "save_search", save)
    cookie, csrf, _ = sign_in(port, ADMIN)
    call(port, "POST", "/search/save", {"csrf": csrf, "q": "corp.example"}, cookie)
    page = call(port, "GET", "/search", cookie=cookie)[2]
    assert "0 of 25 so far. This page follows it by itself." in page
    assert '<meta http-equiv="refresh" content="10;url=/search">' in page
    go.set()
    assert wait_for(lambda: "Saved to OpenCTI" in call(port, "GET", "/search", cookie=cookie)[2])
    assert 'http-equiv="refresh"' not in call(port, "GET", "/search", cookie=cookie)[2]
    monkeypatch.setattr(web.leakradar, "dark_web_search", lambda *a, **k: {"items": [], "total": 0})
    call(port, "POST", "/search/save", {"csrf": csrf, "q": "nothing.example"}, cookie)
    page = call(port, "GET", "/search", cookie=cookie)[2]  # refused at once, nothing started
    assert "nothing.example in the background" not in page and 'http-equiv="refresh"' not in page
    assert "Nothing to save: no dark web posts mention that word." in page


def test_save_search_takes_the_chosen_number_page_by_page_one_report_per_post(monkeypatch):
    def post(n, **kw):
        return {**FOUND["items"][0], "id": f"p{n}", **kw}

    pages = {1: [post(n) for n in range(100)], 2: [post(n) for n in range(100, 150)]}
    pages[2][0] = post(100, truncated=True, content="cut")
    asked = []

    def search(key, s, page=1, page_size=25):
        asked.append((page, page_size))
        return {"total": 150, "items": pages[page]}

    monkeypatch.setattr(web.leakradar, "dark_web_search", search)
    monkeypatch.setattr(web.leakradar, "post", lambda key, pid: post(100, content="whole"))
    sent = []

    class Stix2:
        import_item = None

        def import_bundle_from_json(self, bundle, update=False):
            sent.append((json.loads(bundle), update))
            return taken(bundle)

    api = type("Api", (), {"stix2": Stix2()})()
    job = {"done": 0, "total": 0}
    s = web.leakradar.Search("corp.example", count="all")
    assert web.save_search(api, "key", s, "http://r/post", job) == 150 and job["total"] == 150
    assert job["lost"] == 0  # every object taken
    assert asked == [(1, 100), (2, 100)] and all(update for _, update in sent)
    reports = [o for b, _ in sent for o in b["objects"] if o["type"] == "report"]
    assert len(reports) == 150 and len({r["id"] for r in reports}) == 150
    assert "whole" in json.dumps(sent) and "Summer2026" in json.dumps(sent)  # as found (#203)
    job, asked[:] = {"done": 0, "total": 0}, []
    assert web.save_search(api, "key", web.leakradar.Search("x" * 3, count="25"), "", job) == 25
    assert asked == [(1, 100)]  # 25 wanted: one page, cut
    monkeypatch.setattr(web.leakradar, "dark_web_search", lambda *a, **k: {"items": [], "total": 0})
    with pytest.raises(web.rules.FormError):
        web.save_search(api, "key", s, "", {"done": 0, "total": 0})


SNAP = {"taken": "2026-11-29T10:00:00Z", "version": "7.261127.0",
        "lists": {"labels": ["hex-watch", "leakradar"], "roles": ["Connector"]},
        "counts": {"Report": 10}}  # fmt: skip


def test_an_admin_saves_a_snapshot_and_compares_after_an_upgrade(setup_server, monkeypatch,
                                                                  caplog):  # fmt: skip
    import os
    import stat

    port, chans, _, _ = setup_server
    state = chans.parent
    now = {"value": SNAP}
    monkeypatch.setattr(web.inventory, "take", lambda api: now["value"])
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]
    assert "Upgrade check" in page and "No snapshot saved yet." in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    call(port, "POST", "/upgrade/snapshot/compare", {"csrf": csrf}, cookie)
    assert "No snapshot saved yet." in call(port, "GET", "/upgrade", cookie=cookie)[2]
    with caplog.at_level("INFO"):
        call(port, "POST", "/upgrade/snapshot/save", {"csrf": csrf}, cookie)
    snap_file = state / "inventory.json"
    assert json.loads(snap_file.read_text())["version"] == "7.261127.0"
    assert stat.S_IMODE(os.stat(snap_file).st_mode) == 0o600
    assert "Snapshot saved 2026-11-29T10:00:00Z (OpenCTI 7.261127.0)." in call(
        port, "GET", "/upgrade", cookie=cookie)[2]  # fmt: skip
    assert "upgrade check: snapshot saved (OpenCTI 7.261127.0)" in caplog.text
    now["value"] = {**SNAP, "version": "7.3", "lists": {"labels": ["leakradar", "new"],
                    "roles": ["Connector"]}, "counts": {"Report": 12}}  # fmt: skip
    call(port, "POST", "/upgrade/snapshot/compare", {"csrf": csrf}, cookie)
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]
    assert "1 problem(s): something was removed or a count shrank." in page
    removed = page.index('<li class="err">removed · labels: hex-watch</li>')
    assert removed < page.index("added · labels: new") and "grew · Report: 10 -&gt; 12" in page
    assert "1 lists and counts unchanged." in page
    assert "removed · labels" not in call(port, "GET", "/upgrade", cookie=cookie)[2]  # shown once


def test_analysts_cannot_use_the_upgrade_check(setup_server, monkeypatch):
    port, chans, _, _ = setup_server
    monkeypatch.setattr(web.inventory, "take", lambda api: SNAP)
    cookie, csrf, _ = sign_in(port)
    for path in ("/upgrade/snapshot/save", "/upgrade/snapshot/compare"):
        assert call(port, "POST", path, {"csrf": csrf}, cookie)[0] == 403
    assert not (chans.parent / "inventory.json").exists()


def test_a_broken_snapshot_file_does_not_break_the_upgrade_page(setup_server):
    port, chans, _, _ = setup_server
    (chans.parent / "inventory.json").write_text('{"lists": {}}')
    cookie, _, _ = sign_in(port, ADMIN)
    status, _, page = call(port, "GET", "/upgrade", cookie=cookie)
    assert status == 200 and "No snapshot saved yet." in page


SHA_A, SHA_B = "a" * 40, "b" * 40  # commits on main (#294)


def status(upgrade_dir, **st):
    (upgrade_dir / "state" / "status.json").write_text(json.dumps(st))


def test_the_upgrade_tab_checks_and_starts_an_update_to_main(setup_server, monkeypatch, caplog):
    port, chans, _, _ = setup_server
    up = chans.parent / "upgrade"
    taken = []
    monkeypatch.setattr(
        web.inventory, "take", lambda api: taken.append(1) or {**SNAP, "version": "7.1.0"}
    )
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]
    assert 'href="/upgrade"' in page and "Not checked yet" in page and "Upgrade check" in page
    assert 'class="headline unknown">Not checked yet' in page  # #287: the state is the headline
    assert "Upgrade check" not in call(port, "GET", "/setup", cookie=cookie)[2]  # moved here
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    call(port, "POST", "/upgrade/check", {"csrf": csrf}, cookie)
    assert (up / "request" / "request").read_text() == "check\n"
    status(up, running="7.1.0", tested="7.1.0", newest="7.2.0", state="idle", ready=False,
           release=SHA_A)  # fmt: skip
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]
    assert 'action="/upgrade/run"' not in page and f"{SHA_A[:12]}<" in page
    # #294: a newer OpenCTI that HEX703 does not use yet is flagged, not "up to date"
    assert 'class="headline run">OpenCTI 7.2.0 is out; HEX703 does not use it yet.' in page
    assert "Up to date." not in page and "merged into main first" in page
    status(up, running="7.2.0", tested="7.1.0", newest="7.2.0", state="idle", ready=False,
           release=SHA_A, checked="<b>now</b>")  # fmt: skip
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]
    assert "is out" not in page and "&lt;b&gt;now" in page  # 7.2.0 runs already; escaped
    assert 'class="headline good">Up to date.' in page
    status(up, running="7.1.0", tested="7.1.0", newest="7.3.0", state="idle", ready=True,
           release=SHA_B)  # fmt: skip
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]  # the same OpenCTI (#228)
    assert f"Update ready: HEX703 {SHA_B[:12]}, with OpenCTI 7.1.0" in page
    assert f"Update now to {SHA_B[:12]}<" in page
    head = page.split('class="page-head"')[1].split('class="pair"')[0]
    assert 'class="headline new"' in head
    assert head.index("/upgrade/run") < head.index("/upgrade/check")
    with caplog.at_level("INFO"):
        call(port, "POST", "/upgrade/run", {"csrf": csrf}, cookie)
    assert (up / "request" / "request").read_text() == f"upgrade {SHA_B}\n"
    assert (
        taken == [1]
        and json.loads((chans.parent / "inventory.json").read_text())["version"] == "7.1.0"
    )
    assert f"update to {SHA_B} requested (snapshot saved)" in caplog.text
    call(port, "POST", "/upgrade/run", {"csrf": csrf}, cookie)  # a snapshot for 7.1.0 exists: kept
    assert taken == [1] and "requested (snapshot kept)" in caplog.text


def backup_state(port_dir, name, value):
    (port_dir / "state" / name).write_text(json.dumps(value))


def test_the_backups_tab_sets_the_schedule_and_backs_up_now(setup_server):
    port, chans, _, _ = setup_server
    bk, request = chans.parent / "backup", chans.parent / "backup" / "request" / "request"
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/backups", cookie=cookie)[2]
    assert (
        'href="/backups"' in page and "Every day at 03:30, keeping the newest 7." in page
    )  # default
    assert "No backup reported here yet." in page and "None listed yet" in page
    assert "MONITOR_BACKUP_MAX_HOURS" not in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    form = {"csrf": csrf, "on": "1", "time": "02:15", "keep": "3", "day": ["5", "1", "3", "3"]}
    status, headers, _ = call(port, "POST", "/backups/schedule", form, cookie)
    assert status == 303 and headers["Location"] == "/backups"
    assert request.read_text() == "schedule on 02:15 135 3\n"
    call(port, "POST", "/backups/schedule", {**form, "on": ""}, cookie)  # unchecked: off
    assert request.read_text() == "schedule off 02:15 135 3\n"
    request.unlink()
    for bad in (
        {"time": "24:00"},
        {"time": "2:15"},
        {"time": "02:15;reboot"},
        {"day": []},
        {"day": ["8"]},
        {"day": ["13"]},
        {"keep": "0"},
        {"keep": "100"},
        {"keep": "\u0663"},
    ):
        call(port, "POST", "/backups/schedule", {**form, **bad}, cookie)
        assert not request.exists(), bad
    call(port, "POST", "/backups/now", {"csrf": csrf}, cookie)
    assert request.read_text() == "now\n"
    assert "Backup requested." in call(port, "GET", "/backups", cookie=cookie)[2]
    # what the server's job reports
    backup_state(
        bk,
        "schedule.json",
        {"on": True, "time": "02:15", "days": "135", "keep": 3, "zone": "+03:00"},
    )
    backup_state(bk, "status.json", {"state": "done", "at": 1764635400})
    backup_state(bk, "list.json", [{"name": "20261202T003000Z", "bytes": 2 * 1024**3},
                                   {"name": "20261201T003000Z", "bytes": 1024**3},
                                   {"name": "../../etc", "bytes": 1}])  # fmt: skip
    page = call(port, "GET", "/backups", cookie=cookie)[2]
    assert "Mon, Wed, Fri at 02:15, keeping the newest 3." in page and "(+03:00)" in page
    assert "raise MONITOR_BACKUP_MAX_HOURS" in page  # else Health calls it too old
    assert 'value="02:15"' in page and 'value="3"' in page and 'name="day" value="2">' in page
    assert "Last backup: done, 2025-12-02 00:30 UTC." in plain(page)
    head = page.split('class="page-head"')[1].split('class="pair"')[0]  # #287: state, then action
    assert 'class="headline good"' in head and 'action="/backups/now"' in head
    assert page.index('class="pair"') < page.index("Automatic backups") < page.index("2 backups")
    assert "2 backups, 3.0 GB in all." in page and "etc" not in page
    assert "2026-12-02 00:30 UTC" in plain(page) and 'style="width:50.0%"' in page
    backup_state(bk, "status.json", {"state": "running", "at": int(time.time()) - 60})
    page = call(port, "GET", "/backups", cookie=cookie)[2]
    assert "Backing up now." in page and 'action="/backups/now"' not in page
    assert 'class="headline run"' in page
    request.unlink()
    call(port, "POST", "/backups/now", {"csrf": csrf}, cookie)  # a second one while running
    assert not request.exists()
    assert "A backup is already running." in call(port, "GET", "/backups", cookie=cookie)[2]
    backup_state(bk, "status.json", {"state": "running", "at": 1764635400})  # cut off long ago
    page = call(port, "GET", "/backups", cookie=cookie)[2]
    assert "The last backup failed" in page and 'action="/backups/now"' in page
    assert 'class="headline bad"' in page
    call(port, "POST", "/backups/now", {"csrf": csrf}, cookie)
    assert request.read_text() == "now\n"
    backup_state(bk, "status.json", {"state": "failed", "at": 1764635400})
    assert "The last backup failed" in call(port, "GET", "/backups", cookie=cookie)[2]
    backup_state(bk, "status.json", {"state": "failed"})  # no time: nothing to colour red
    assert 'class="headline unknown"' in call(port, "GET", "/backups", cookie=cookie)[2]
    backup_state(bk, "schedule.json", {"on": False, "time": "x", "days": "9", "keep": "7"})
    assert (
        "Every day at 03:30" in call(port, "GET", "/backups", cookie=cookie)[2]
    )  # not ours: default
    entries = [a for a in audit(chans.parent) if a["action"].startswith("/backups/")]
    assert {a["action"] for a in entries} == {"/backups/schedule", "/backups/now"}
    assert any(a["detail"] == "backup schedule on 02:15 135 3" for a in entries)


def test_analysts_do_not_see_or_use_the_backups_tab(setup_server):
    port, chans, _, _ = setup_server
    cookie, csrf, _ = sign_in(port)
    assert 'href="/backups"' not in call(port, "GET", "/health", cookie=cookie)[2]
    assert call(port, "GET", "/backups", cookie=cookie)[0] == 404
    for path in ("/backups/now", "/backups/schedule"):
        form = {"csrf": csrf, "on": "1", "time": "02:15", "keep": "3", "day": ["1"]}
        assert call(port, "POST", path, form, cookie)[0] == 403
    assert not (chans.parent / "backup" / "request" / "request").exists()


def test_the_backups_tab_says_when_the_servers_folder_is_missing(setup_server):
    port, chans, _, _ = setup_server
    (chans.parent / "backup" / "request").rmdir()
    cookie, _, _ = sign_in(port, ADMIN)
    csrf = re.search(
        r'name="csrf" value="([^"]+)"', call(port, "GET", "/backups", cookie=cookie)[2]
    ).group(1)
    call(port, "POST", "/backups/now", {"csrf": csrf}, cookie)
    assert "deploy/backup/request) is missing" in call(port, "GET", "/backups", cookie=cookie)[2]


def test_the_upgrade_tab_shows_a_running_or_failed_update_and_refuses_a_second(setup_server):
    port, chans, _, _ = setup_server
    up = chans.parent / "upgrade"
    cookie, _, _ = sign_in(port, ADMIN)
    status(up, running="7.1.0", tested="7.2.0", state="running", step="back up", ready=True,
           release=SHA_A)  # fmt: skip
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]
    assert "Updating now: back up." in page and 'action="/upgrade/run"' not in page
    assert 'action="/upgrade/check"' not in page and 'class="headline run"' in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    call(port, "POST", "/upgrade/run", {"csrf": csrf}, cookie)
    assert not (up / "request" / "request").exists()
    assert "No newer HEX703 code is ready" in call(port, "GET", "/upgrade", cookie=cookie)[2]

    # #229: "running" with nothing written for longer than any step takes: the job was killed
    def stamp(hours):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours * 3600))

    status(up, running="7.1.0", state="running", step="build our images", updated=stamp(1),
           release=SHA_A)  # fmt: skip
    assert 'class="headline run">Updating now: build our images.' in call(
        port, "GET", "/upgrade", cookie=cookie)[2]  # fmt: skip
    status(up, running="7.1.0", state="running", step="build our images", updated=stamp(7),
           release=SHA_A, ready=True)  # fmt: skip
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]
    assert 'class="headline bad">The update may have stopped: no news since' in page
    assert "during: build our images." in page and "deploy/upgrade/state/upgrade.log" in page
    head = page.split('class="page-head"')[1].split('class="pair"')[0]
    assert 'action="/upgrade/check"' in head and 'action="/upgrade/run"' not in head
    call(port, "POST", "/upgrade/run", {"csrf": csrf}, cookie)
    assert not (up / "request" / "request").exists()  # still no second update meanwhile
    status(up, running="7.1.0", state="running", step="x", updated="not a time", release=SHA_A)
    assert 'class="headline run">Updating now' in call(port, "GET", "/upgrade", cookie=cookie)[2]
    status(up, running="7.2.0", tested="7.2.0", state="failed", step="build our images",
           result="see deploy/upgrade/state/upgrade.log", release=SHA_A,
           ready=False)  # fmt: skip
    page = call(port, "GET", "/upgrade", cookie=cookie)[2]
    assert "The last update stopped at: build our images." in page and "Up to date." in page
    assert 'class="headline bad">The last update stopped' in page


@pytest.mark.parametrize("st", [
    {"tested": "7.2.0"},  # written before #228
    {"tested": "7.2.0", "release": "", "ready": False},
    {"tested": "7.2.0", "release": SHA_A, "ready": "true"},
    {"tested": "7.2.0", "release": f"{SHA_A}\nupgrade {SHA_B}", "ready": True},
    {"tested": "7.2.0", "release": "2026.12.02", "ready": True},  # a release name from before #294
    {"tested": "7.2.0", "release": SHA_A.upper(), "ready": True},
    {"tested": "7.2.0", "release": SHA_A[:12], "ready": True},
    {"tested": "7.2.0", "release": [SHA_A], "ready": True},
])  # fmt: skip
def test_the_upgrade_tab_offers_nothing_the_server_did_not_name_a_ready_release(setup_server, st):
    port, chans, _, _ = setup_server
    up = chans.parent / "upgrade"
    status(up, running="7.1.0", state="idle", **st)
    cookie, _, _ = sign_in(port, ADMIN)
    code, _, page = call(port, "GET", "/upgrade", cookie=cookie)
    assert code == 200 and 'action="/upgrade/run"' not in page
    assert ("newest code is not known yet" in page) == (not st.get("release"))
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    call(port, "POST", "/upgrade/run", {"csrf": csrf}, cookie)
    assert not (up / "request" / "request").exists()


def test_analysts_cannot_see_or_use_the_upgrade_tab(setup_server):
    port, chans, _, _ = setup_server
    status(chans.parent / "upgrade", running="7.1.0", tested="7.2.0", state="idle", ready=True,
           release=SHA_A)  # fmt: skip
    cookie, csrf, _ = sign_in(port)
    assert call(port, "GET", "/upgrade", cookie=cookie)[0] == 404
    for path in ("/upgrade/check", "/upgrade/run"):
        assert call(port, "POST", path, {"csrf": csrf}, cookie)[0] == 403
    assert not (chans.parent / "upgrade" / "request" / "request").exists()


def test_a_missing_request_folder_is_said_plainly(setup_server):
    port, chans, _, _ = setup_server
    (chans.parent / "upgrade" / "request").rmdir()
    cookie, _, _ = sign_in(port, ADMIN)
    csrf = re.search(
        r'name="csrf" value="([^"]+)"', call(port, "GET", "/upgrade", cookie=cookie)[2]
    ).group(1)
    call(port, "POST", "/upgrade/check", {"csrf": csrf}, cookie)
    assert "deploy/upgrade/request) is missing or not writable" in call(
        port, "GET", "/upgrade", cookie=cookie)[2]  # fmt: skip


def test_a_save_stops_when_the_user_is_gone(monkeypatch):
    monkeypatch.setattr(web.leakradar, "dark_web_search",
                        lambda *a, **k: {"total": 5, "items": [FOUND["items"][0]]})  # fmt: skip
    api = type(
        "Api", (), {"stix2": type("S", (), {"import_bundle_from_json": lambda *a, **k: 0})()}
    )()
    with pytest.raises(web.rules.FormError, match="stopped"):
        web.save_search(api, "key", web.leakradar.Search("corp"), "", {"done": 0, "total": 0},
                        keep_going=lambda: False)  # fmt: skip


LOCKED = {"username_masked": "j***@corp.example", "url": "https://vpn.corp.example/x?t=1",
          "added_at": "2026-11-01", "unlocked": False}  # fmt: skip
LEAKS = {"items": [LOCKED], "total": 5, "total_unlocked": 2}


def logins_server(setup_server, monkeypatch):
    port, chans, _, _ = setup_server
    (chans.parent / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")
    monkeypatch.setattr(web.leakradar, "points", lambda key: 900)
    counts = {"employees": 5, "customers": 1, "third_parties": 0}
    monkeypatch.setattr(web.unlock, "counts", lambda key, d: counts)
    monkeypatch.setattr(web.unlock, "logins", lambda key, t, g, page=1, size=25: LEAKS)
    return port, chans.parent


def test_leaked_logins_show_counts_and_cost_with_spending_off_by_default(setup_server, monkeypatch):
    port, state = logins_server(setup_server, monkeypatch)
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/logins?q=corp.example&group=employees", cookie=cookie)[2]
    assert (
        "5 employees, 1 customers, 0 third parties" in page
        and "5 logins: 2 unlocked, 3 locked" in page
    )
    assert "Spending is off (daily cap 0)" in page and 'action="/logins/unlock"' not in page
    assert "j***@corp.example" in page and "t=1" not in page and "No unlocks yet." in page
    # #287: today's spending is the headline; search and logins wide, spending beside them
    assert 'class="headline unknown">Spent today: 0 of 0 points.' in page
    split = page.split('class="split"')[1]
    assert split.index('action="/logins"') < split.index("j***@corp.example")
    assert split.index("j***@corp.example") < split.index('action="/logins/cap"')


def test_an_admin_sets_the_cap_unlocks_on_confirm_and_sees_passwords_once(setup_server, monkeypatch,
                                                                         caplog):  # fmt: skip
    port, state = logins_server(setup_server, monkeypatch)
    spent = []

    def fake_unlock(key, target, group, n, state_dir, user, now=None, session=None):
        spent.append((target, group, n, user))
        with open(f"{state_dir}/{web.unlock.LEDGER}", "a") as f:
            f.write(json.dumps({"at": "2026-11-30T10:00:00Z", "user": user, "target": target,
                                "group": group, "unlocked": 1, "points": 1}) + "\n")  # fmt: skip
        return [{"username": "jdoe@corp.example", "password": "Hunter2", "unlocked": True}], 1

    monkeypatch.setattr(web.unlock, "unlock", fake_unlock)
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/logins?q=corp.example", cookie=cookie)[2]
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    call(port, "POST", "/logins/cap", {"csrf": csrf, "cap": "50"}, cookie)
    page = call(port, "GET", "/logins?q=corp.example", cookie=cookie)[2]
    assert "Daily cap set to 50 points." in page and "you can unlock up to 3 now" in page
    assert 'class="headline good">Spent today: 0 of 50 points.' in page
    assert 'action="/logins/unlock"' not in page and spent == []  # choosing a number is a GET
    page = call(port, "GET", "/logins?q=corp.example&group=employees&n=3", cookie=cookie)[2]
    assert "Unlock up to 3 logins for corp.example Employees: at most 3 points." in page
    form = confirm_form(port, cookie, n="3")  # exactly what the page posts
    with caplog.at_level("INFO"):
        status, headers, _ = call(port, "POST", "/logins/unlock", form, cookie)
        assert call(port, "POST", "/logins/unlock", form, cookie)[0] == 303  # a double submit
    assert status == 303 and headers["Location"] == "/logins?q=corp.example&group=employees"
    assert spent == [("corp.example", "employees", 3, "boss")]  # spent once
    assert "LeakRadar unlock: corp.example employees: 1, 1 points" in caplog.text
    page = call(port, "GET", "/logins?q=corp.example&group=employees", cookie=cookie)[2]
    assert "That confirm page was already used" in page and "Hunter2" in page
    assert "Hunter2" not in call(port, "GET", "/logins?q=corp.example", cookie=cookie)[2]  # once
    assert "Hunter2" not in caplog.text


def confirm_form(port, cookie, q="corp.example", n="2"):
    """The fields of the rendered confirm form, as a browser would post them; None if absent."""
    page = call(port, "GET", f"/logins?q={q}&group=employees&n={n}", cookie=cookie)[2]
    found = re.search(r'<form method="post" action="/logins/unlock".*?</form>', page, re.S)
    return found and dict(re.findall(r'name="(\w+)" value="([^"]*)"', found.group(0)))


@pytest.mark.parametrize("change", [{"nonce": "forged"}, {"nonce": ""}, {"n": "3"},
                                    {"q": "other.example"}, {"group": "customers"}])  # fmt: skip
def test_an_unlock_without_its_own_confirm_page_spends_nothing(setup_server, monkeypatch, change):
    port, state = logins_server(setup_server, monkeypatch)
    monkeypatch.setattr(web.unlock, "unlock", lambda *a, **k: pytest.fail("spent"))
    (state / web.unlock.CAP_FILE).write_text(json.dumps({"daily_cap": 50}))
    cookie, _, _ = sign_in(port, ADMIN)
    form = confirm_form(port, cookie)
    call(port, "POST", "/logins/unlock", {**form, **change}, cookie)
    page = call(port, "GET", "/logins?q=corp.example&group=employees", cookie=cookie)[2]
    assert "That confirm page was already used" in page


def test_a_number_over_what_may_be_spent_gets_no_confirm_page(setup_server, monkeypatch):
    port, state = logins_server(setup_server, monkeypatch)
    (state / web.unlock.CAP_FILE).write_text(json.dumps({"daily_cap": 50}))
    cookie, _, _ = sign_in(port, ADMIN)
    assert confirm_form(port, cookie, n="4") is None  # 3 locked


def test_bought_logins_show_for_their_target_only_and_survive_a_leakradar_error(
        setup_server, monkeypatch):  # fmt: skip
    port, state = logins_server(setup_server, monkeypatch)
    (state / web.unlock.CAP_FILE).write_text(json.dumps({"daily_cap": 50}))
    bought = [{"username": "jdoe@corp.example", "password": "Hunter2", "unlocked": True}]
    monkeypatch.setattr(web.unlock, "unlock", lambda *a, **k: (bought, 1))
    cookie, _, _ = sign_in(port, ADMIN)
    call(port, "POST", "/logins/unlock", confirm_form(port, cookie), cookie)
    assert "Hunter2" not in call(port, "GET", "/logins?q=other.example", cookie=cookie)[2]

    def down(*a, **k):
        raise web.leakradar.LeakRadarError("LeakRadar GET /profile: HTTP 502")

    monkeypatch.setattr(web.leakradar, "points", down)
    page = call(port, "GET", "/logins?q=corp.example&group=employees", cookie=cookie)[2]
    assert "HTTP 502" in page and "Hunter2" in page


def test_every_page_of_logins_can_be_reached(setup_server, monkeypatch):
    port, state = logins_server(setup_server, monkeypatch)
    asked = []
    many = {"items": [LOCKED], "total": 60, "total_unlocked": 0}
    monkeypatch.setattr(web.unlock, "logins",
                        lambda key, t, g, page=1, size=25: asked.append(page) or many)  # fmt: skip
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/logins?q=corp.example&group=employees&page=2", cookie=cookie)[2]
    assert asked == [2] and "Page 2 of 3" in page
    assert "page=1" in page and "page=3" in page
    call(port, "GET", "/logins?q=corp.example&page=x", cookie=cookie)
    assert asked[-1] == 1


def test_the_ledger_shows_an_unsettled_reservation_and_an_admin_repairs_a_torn_line(
        setup_server, monkeypatch, caplog):  # fmt: skip
    port, state = logins_server(setup_server, monkeypatch)
    (state / web.unlock.LEDGER).write_text(
        '{"id": "a", "at": "2026-11-30T09:00:00Z", "user": "boss", "reserved": 7}\n{"id": "b"'
    )
    cookie, _, _ = sign_in(port, ADMIN)
    page = call(port, "GET", "/logins", cookie=cookie)[2]
    assert "no result recorded: 7 points reserved and counted" in page
    assert 'action="/logins/repair"' in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    with caplog.at_level("INFO"):
        call(port, "POST", "/logins/repair", {"csrf": csrf}, cookie)
    page = call(port, "GET", "/logins", cookie=cookie)[2]
    assert "1 unreadable line(s) set aside" in page and 'action="/logins/repair"' not in page
    assert "LeakRadar ledger repaired: 1" in caplog.text


def test_analysts_cannot_search_unlock_or_set_the_cap(setup_server, monkeypatch):
    port, state = logins_server(setup_server, monkeypatch)
    monkeypatch.setattr(web.unlock, "unlock", lambda *a, **k: pytest.fail("spent"))
    cookie, csrf, _ = sign_in(port)
    assert 'href="/logins"' not in call(port, "GET", "/watchlist", cookie=cookie)[2]
    assert call(port, "GET", "/logins?q=corp.example", cookie=cookie)[0] == 404
    for path, form in [
        ("/logins/unlock", {"q": "corp.example", "group": "employees", "n": "1"}),
        ("/logins/cap", {"cap": "99"}),
        ("/logins/repair", {}),
        ("/logins/save", {"q": "corp.example"}),
    ]:
        assert call(port, "POST", path, {"csrf": csrf, **form}, cookie)[0] == 403
    assert not (state / web.unlock.CAP_FILE).exists()


def test_save_logins_sends_unlocked_passwords_only(monkeypatch):
    found = {"username": "jdoe@corp.example", "password": "Hunter2", "unlocked": True,
             "url": "https://vpn.corp.example/x"}  # fmt: skip
    leaks = {"items": [found, {**LOCKED, "password": "LockedPw"}], "total": 2}
    monkeypatch.setattr(web.unlock, "logins", lambda *a, **k: leaks)
    sent = []

    def keep(self, b, update=False):
        sent.append(b)
        return taken(b)

    stix2 = type("S", (), {"import_item": None, "import_bundle_from_json": keep})()
    api = type("Api", (), {"stix2": stix2})()
    assert web.save_logins(api, "key", "corp.example", "employees") == 2
    assert "password: `Hunter2`" in sent[0] and "LockedPw" not in sent[0]


def test_objects_opencti_did_not_take_are_shown_not_reported_as_saved(monkeypatch):
    monkeypatch.setattr(web.stix_import, "import_bundle", lambda api, b, update=True: ["report--x"])
    monkeypatch.setattr(web.unlock, "logins", lambda *a, **k: {"items": [LOCKED], "total": 1})
    with pytest.raises(web.rules.FormError, match="not_taken"):
        web.save_logins(None, "key", "corp.example", "employees")
    tx = lambda k, **kw: web.t(k, "en", **kw)  # noqa: E731
    line = web._job_line({"q": "corp", "done": 3, "state": "done", "lost": 2}, tx)
    assert line.startswith('<p class="err">') and "OpenCTI did not take 2 objects" in line
    assert '<p class="msg">' in web._job_line({"q": "corp", "done": 3, "state": "done"}, tx)


def test_sign_ins_and_sign_outs_are_recorded_without_the_credentials(setup_server, caplog):
    port, chans, _, _ = setup_server
    token, cookie = login_form(port)
    bad = {"email": "x@hex.test", "password": "wrong-pass", "csrf": token}
    with caplog.at_level("INFO"):
        call(port, "POST", "/login", bad, cookie)
        call(port, "POST", "/login", {"token": "wrong-token", "csrf": token}, cookie)
        cookie, csrf, _ = sign_in(port)
        call(port, "POST", "/logout", {"csrf": csrf}, cookie)
    rows = [(x["action"], x["result"], x["user_id"], x["target"]) for x in audit(chans.parent)]
    assert rows == [
        ("sign-in", "refused", None, "x@hex.test"),
        ("sign-in", "refused", None, "API token"),
        ("sign-in", "ok", "u-analyst", ""),
        ("sign-out", "ok", "u-analyst", ""),
    ]
    both = (chans.parent / "audit.jsonl").read_text() + caplog.text
    assert "wrong-pass" not in both and "wrong-token" not in both and GOOD not in both
    assert (chans.parent / "audit.jsonl").stat().st_mode & 0o777 == 0o600


def test_viewing_passwords_is_recorded_with_how_many(setup_server, monkeypatch, caplog):
    port, state = logins_server(setup_server, monkeypatch)
    row = {"username": "jdoe@corp.example", "password": "Hunter2", "unlocked": True}
    found = {"items": [LOCKED, row], "total": 2, "total_unlocked": 1}
    monkeypatch.setattr(web.unlock, "logins", lambda key, t, g, page=1, size=25: found)
    cookie, _, _ = sign_in(port, ADMIN)
    with caplog.at_level("INFO"):
        page = call(port, "GET", "/logins?q=corp.example&group=employees", cookie=cookie)[2]
    last = audit(state)[-1]
    assert "Hunter2" in page and last["user_id"] == "u-boss" and last["result"] == "ok"
    assert last["action"] == "logins.view" and last["target"] == "corp.example employees page 1"
    assert last["detail"] == "1 passwords shown"
    assert "Hunter2" not in caplog.text + (state / "audit.jsonl").read_text()


def test_searches_are_recorded_with_the_user(setup_server, monkeypatch):
    port, _ = search_server(setup_server, monkeypatch)
    state = setup_server[1].parent
    cookie, _, _ = sign_in(port, ADMIN)
    call(port, "GET", "/search", cookie=cookie)  # no query: nothing searched
    assert audit(state)[-1]["action"] == "sign-in"
    call(port, "GET", "/search?q=corp.example", cookie=cookie)
    last = audit(state)[-1]
    assert (last["action"], last["target"], last["user_id"]) == ("search", "corp.example", "u-boss")
    assert last["detail"] == "40 posts found"
    call(port, "GET", "/search?q=syria&field=everything", cookie=cookie)
    assert audit(state)[-1]["result"] == "refused"


def test_a_save_is_recorded_when_it_starts_and_when_it_ends(setup_server, monkeypatch):
    port, _ = search_server(setup_server, monkeypatch)
    state = setup_server[1].parent
    cookie, csrf, _ = sign_in(port, ADMIN)
    call(port, "POST", "/search/save", {"csrf": csrf, "q": "corp.example"}, cookie)
    assert wait_for(lambda: audit(state)[-1]["result"] == "ok")
    start, end = audit(state)[-2:]
    assert start["result"] == "started" and start["id"] == end["id"]
    assert end["detail"] == "1 of 25 posts, 0 objects not taken" and end["action"] == "search.save"


def test_a_refused_action_and_page_are_recorded_with_who_asked(setup_server, monkeypatch):
    port, state = logins_server(setup_server, monkeypatch)
    cookie, csrf, _ = sign_in(port)
    call(port, "POST", "/logins/unlock", {"csrf": csrf, "q": "corp.example", "n": "1"}, cookie)
    call(port, "GET", "/leakradar/post?id=p_1", cookie=cookie)
    for path in ("/setup", "/logins?q=a.example", "/upgrade", "/search?q=a.example"):
        call(port, "GET", path, cookie=cookie)
    rows = audit(state)[1:]
    assert {x["result"] for x in rows} == {"refused"} and {x["user_id"] for x in rows} == {
        "u-analyst"
    }
    assert [x["action"] for x in rows] == [
        "/logins/unlock", "post.reveal", "setup.view", "logins.view", "upgrade.view", "search",
    ]  # fmt: skip


def test_a_form_value_cannot_forge_a_log_line(setup_server, monkeypatch, caplog):
    port, state = logins_server(setup_server, monkeypatch)
    monkeypatch.setattr(web, "save_logins", lambda *a: 1)
    cookie, csrf, _ = sign_in(port, ADMIN)
    forged = 'x\n2026-12-01 WARNING AUDIT {"user": "ghost"}\r\x1b[2K\u2028end'
    with caplog.at_level("INFO"):
        form = {"csrf": csrf, "q": "jdoe@corp.example", "group": forged}
        call(port, "POST", "/logins/save", form, cookie)
    rows = audit(state)  # every line parses
    assert {x["user"] for x in rows} == {"boss"} and len(rows) == 3  # sign-in, started, ok
    assert rows[1]["id"] == rows[2]["id"]
    assert rows[-1]["target"] == f"jdoe@corp.example {forged}"
    lines = [x.getMessage() for x in caplog.records if x.getMessage().startswith("AUDIT")]
    assert len(lines) == 3 and all(x.isascii() and x.isprintable() for x in lines)


def test_watchlist_changes_are_recorded(setup_server):
    port, chans, _, _ = setup_server
    cookie, csrf, _ = sign_in(port)
    call(port, "POST", "/unwatch", {"csrf": csrf, "id": "t-1"}, cookie)
    call(port, "POST", "/term", {"csrf": csrf, "id": "gone"}, cookie)
    rows = audit(chans.parent)[-4:]
    assert [(x["result"], x["target"], x["detail"]) for x in rows] == [
        ("started", "t-1", ""), ("ok", "t-1", "<b>acme</b>"),
        ("started", "gone", ""), ("refused", "gone", "settings.error.no_term"),
    ]  # fmt: skip


def test_what_cannot_be_recorded_is_neither_done_nor_shown(setup_server, monkeypatch):
    port, state = logins_server(setup_server, monkeypatch)
    bought = [{"username": "jdoe@corp.example", "password": "Hunter2", "unlocked": True}]
    (state / web.unlock.CAP_FILE).write_text(json.dumps({"daily_cap": 50}))
    monkeypatch.setattr(web.unlock, "unlock", lambda *a, **k: (bought, 1))
    monkeypatch.setattr(web.leakradar, "post", lambda key, pid: POST)
    cookie, csrf, _ = sign_in(port, ADMIN)
    call(port, "POST", "/logins/unlock", confirm_form(port, cookie), cookie)
    ready = confirm_form(port, cookie, q="other.example")  # leaves the bought logins unseen
    log = state / "audit.jsonl"
    log.unlink()
    log.mkdir()  # cannot be opened for writing
    done = []
    monkeypatch.setattr(web.unlock, "unlock", lambda *a, **k: done.append("unlock") or ([], 0))
    monkeypatch.setattr(web.leakradar, "dark_web_search", lambda *a, **k: done.append("search"))
    monkeypatch.setattr(web.leakradar, "post", lambda *a: done.append("post"))
    view = "/logins?q=corp.example&group=employees"
    for path in (view, "/leakradar/post?id=p_1", "/search?q=corp.example"):
        status, _, body = call(port, "GET", path, cookie=cookie)
        assert status == 503 and "audit log could not be written" in body
        assert "Hunter2" not in body and "Summer2026" not in body
    for path, form in [
        ("/logins/cap", {"cap": "99"}), ("/setup/restart", {"service": "monitor"}),
        ("/unwatch", {"id": "t-1"}), ("/search/save", {"q": "corp.example"}),
        ("/logins/unlock", ready),
    ]:  # fmt: skip
        assert call(port, "POST", path, {"csrf": csrf, **form}, cookie)[0] == 503
    assert done == []
    assert web.unlock.read_cap(str(state)) == 50 and not setup_server[3]
    sign_in(port, ADMIN)  # signing in still works, to see Health and fix it
    log.rmdir()
    assert "Hunter2" in call(port, "GET", view, cookie=cookie)[2]  # paid for: not lost


def test_a_torn_line_does_not_swallow_the_next_one(tmp_path):
    log = web.Audit(str(tmp_path))
    (tmp_path / "audit.jsonl").write_text('{"torn')
    log.write({"id": "u", "name": "n"}, "a", "ok", "x" * 1000)
    torn, line = (tmp_path / "audit.jsonl").read_text().splitlines()
    assert torn == '{"torn' and len(json.loads(line)["target"]) == 300


def test_a_result_that_cannot_be_recorded_is_not_shown(setup_server, monkeypatch):
    """The "started" line is written, then the disk fills up: nothing is shown."""
    port, _ = search_server(setup_server, monkeypatch)
    monkeypatch.setattr(web.unlock, "logins", lambda *a: LEAKS)
    monkeypatch.setattr(web.leakradar, "post", lambda key, pid: POST)
    cookie, _, _ = sign_in(port, ADMIN)
    write = web.Audit._append

    def full(self, data):
        if b'"started"' not in data:
            raise OSError(28, "No space left on device")
        write(self, data)

    monkeypatch.setattr(web.Audit, "_append", full)
    for path in ("/search?q=corp.example", "/leakradar/post?id=p_1", "/logins?q=jdoe@corp.example"):
        status, _, body = call(port, "GET", path, cookie=cookie)
        assert status == 503 and "seller01" not in body and "j***" not in body


def test_failures_are_recorded_without_their_message(setup_server, monkeypatch, caplog):
    port, _ = search_server(setup_server, monkeypatch)
    state = setup_server[1].parent
    cookie, csrf, _ = sign_in(port, ADMIN)

    def down(*a, **k):
        raise web.leakradar.LeakRadarError("secret-in-message")

    def crash(*a, **k):
        raise RuntimeError("secret-in-message")

    monkeypatch.setattr(web.leakradar, "post", down)
    call(port, "GET", "/leakradar/post?id=p_1", cookie=cookie)
    monkeypatch.setattr(web.unlock, "logins", down)
    monkeypatch.setattr(web.unlock, "counts", down)
    call(port, "GET", "/logins?q=corp.example", cookie=cookie)
    monkeypatch.setattr(web.setup, "restart", crash)
    call(port, "POST", "/setup/restart", {"csrf": csrf, "service": "monitor"}, cookie)
    monkeypatch.setattr(web.leakradar, "dark_web_search", crash)
    call(port, "POST", "/search/save", {"csrf": csrf, "q": "corp.example"}, cookie)
    assert wait_for(lambda: audit(state)[-1]["result"] == "failed")
    monkeypatch.setattr(web.App, "sign_in", crash)
    token, login = login_form(port)
    call(port, "POST", "/login", {"token": "x", "csrf": token}, login)
    rows = [(x["action"], x["result"]) for x in audit(state) if x["result"] != "started"]
    assert rows == [
        ("sign-in", "ok"), ("post.reveal", "failed"), ("logins.view", "failed"),
        ("/setup/restart", "failed"), ("search.save", "failed"), ("sign-in", "refused"),
    ]  # fmt: skip
    assert "secret-in-message" not in (state / "audit.jsonl").read_text()
    ids = [x["id"] for x in audit(state)[1:-1]]
    assert ids[::2] == ids[1::2] and len(set(ids)) == 4  # a result repeats its started id


@pytest.mark.parametrize(
    "how, result, why",
    [
        ("stopped", "partial", "settings.search.job.stopped"),
        ("crash", "partial", "RuntimeError"),
        ("nothing", "refused", "settings.search.nothing_to_save"),
    ],
)
def test_a_save_that_did_not_finish_says_how_far_it_got(
    setup_server, monkeypatch, how, result, why
):
    port, _ = search_server(setup_server, monkeypatch)
    state = setup_server[1].parent

    def save(api, key, search, reveal, job, keep_going, plan=None):
        if how != "nothing":
            job.update(done=100, total=250, lost=2)
        if how == "crash":
            raise RuntimeError("x")
        raise web.rules.FormError(why)

    monkeypatch.setattr(web, "save_search", save)
    cookie, csrf, _ = sign_in(port, ADMIN)
    call(port, "POST", "/search/save", {"csrf": csrf, "q": "corp.example"}, cookie)
    assert wait_for(lambda: audit(state)[-1]["action"] == "search.save"
                    and audit(state)[-1]["result"] != "started")  # fmt: skip
    last = audit(state)[-1]
    counts = "0 of 25 posts, 0" if how == "nothing" else "100 of 250 posts, 2"  # total at once
    assert last["result"] == result and last["detail"] == f"{counts} objects not taken {why}"


def test_a_finished_save_with_rejected_objects_is_partial(setup_server, monkeypatch):
    port, _ = search_server(setup_server, monkeypatch)
    state = setup_server[1].parent
    monkeypatch.setattr(web, "save_search", lambda api, key, q, u, job, go, plan: job.update(
        done=5, total=5, lost=1))  # fmt: skip
    cookie, csrf, _ = sign_in(port, ADMIN)
    call(port, "POST", "/search/save", {"csrf": csrf, "q": "corp.example"}, cookie)
    assert wait_for(lambda: audit(state)[-1]["result"] == "partial")


def test_a_view_drops_only_the_bought_logins_it_showed(setup_server, monkeypatch):
    port, state = logins_server(setup_server, monkeypatch)
    (state / "leakradar_token").write_text("lr_old_key_not_real_0123456789abc\n")
    old, new = ({"key": ("jdoe@corp.example", "employees"), "items": [
        {"username": "jdoe@corp.example", "password": p, "unlocked": True}]}
        for p in ("First1", "Second2"))  # fmt: skip
    s = {"csrf": "c", "name": "boss", "admin": True, "flash": None, "unlocked_logins": old}
    form = {"q": ["jdoe@corp.example"], "group": ["employees"]}

    def view(record):
        return web.logins_page(s, "en", {"state": str(state)}, "key", form, record)

    # a second unlock ends while the page is made
    body = view(lambda *a: s.update(unlocked_logins=new))
    assert "First1" in body and s["unlocked_logins"] is new
    # another request showed the same rows first
    assert "Second2" in view(lambda *a: s.pop("unlocked_logins"))


def test_a_request_line_cannot_forge_a_log_line(server, caplog):
    port, _, _, _ = server
    with caplog.at_level("INFO"), socket.create_connection(("127.0.0.1", port), timeout=5) as c:
        c.sendall(b"GET /x\x1b[2K\x9b HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        while c.recv(4096):
            pass
    lines = [x.getMessage() for x in caplog.records if "/x" in x.getMessage()]
    assert lines and all(x.isprintable() for x in lines)


def test_lines_are_whole_and_synced_under_concurrent_writers(tmp_path, monkeypatch):
    log, synced, busy = web.Audit(str(tmp_path)), [], []
    append, sync = log._append, os.fsync

    def alone(data):
        assert not busy, "two writers at once"
        busy.append(1)
        time.sleep(0.002)
        append(data)
        busy.pop()

    log._append = alone
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(fd) or sync(fd))
    errors = []

    def many():
        try:
            for _ in range(10):
                log.write({"id": "u", "name": "n"}, "a", "ok")
        except AssertionError as e:
            errors.append(e)

    threads = [threading.Thread(target=many) for _ in range(5)]
    [x.start() for x in threads]
    [x.join() for x in threads]
    assert not errors and len(audit(tmp_path)) == len(synced) == 50


def test_a_short_write_counts_as_not_written(tmp_path, monkeypatch):
    log = web.Audit(str(tmp_path))
    real = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: real(fd, data[:5]))
    with pytest.raises(web.AuditError):
        log.write({"id": "u", "name": "n"}, "a", "ok")


def tabs_of(port, token):
    cookie, _, _ = sign_in(port, token)
    page = call(port, "GET", "/watchlist", cookie=cookie)[2]
    return cookie, set(
        re.findall(r'<nav class="tabs">(.*?)</nav>', page, re.S)[0].split('href="')[1:]
    )


@pytest.mark.parametrize("token, shown, hidden", [
    ("search-token", ["/search"], ["/logins", "/upgrade", "/setup"]),
    ("reveal-token", ["/logins"], ["/search", "/upgrade", "/setup"]),
    ("budget-token", [], ["/search", "/logins", "/upgrade", "/setup"]),
    ("other-token", [], ["/search", "/logins", "/upgrade", "/setup"]),
])  # fmt: skip
def test_an_opencti_group_opens_its_own_tab_only(setup_server, monkeypatch, token, shown, hidden):
    port, _ = logins_server(setup_server, monkeypatch)
    cookie, nav = tabs_of(port, token)
    paths = {x.split('"')[0] for x in nav}
    assert set(shown) <= paths and not set(hidden) & paths
    for path in ("/setup", "/upgrade", *hidden):  # not shown, not there
        assert call(port, "GET", path, cookie=cookie)[0] == 404, path


def test_each_group_may_do_its_own_action_and_no_other(setup_server, monkeypatch):
    port, state = logins_server(setup_server, monkeypatch)
    monkeypatch.setattr(web.unlock, "unlock", lambda *a, **k: ([], 0))
    (state / web.unlock.CAP_FILE).write_text(json.dumps({"daily_cap": 50}))

    def post(token, path, form):
        cookie, _, _ = sign_in(port, token)
        page = call(port, "GET", "/watchlist", cookie=cookie)[2]
        csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        return call(port, "POST", path, {"csrf": csrf, **form}, cookie)[0]

    unlock = {"q": "corp.example", "group": "employees", "n": "1"}
    for token in ("search-token", "reveal-token", "budget-token", "other-token"):
        assert post(token, "/logins/unlock", unlock) == 403, token  # spending: HEX703 Spend only
    for token in ("search-token", "reveal-token", "spender-token", "other-token"):
        assert post(token, "/logins/cap", {"cap": "99"}) == 403, (
            token
        )  # the cap: HEX703 Budget only
    assert json.loads((state / web.unlock.CAP_FILE).read_text())["daily_cap"] == 50
    for token in ("search-token", "spender-token", "budget-token"):
        assert post(token, "/setup/test", {}) == 403, token  # Setup stays with admins
    assert post("budget-token", "/logins/cap", {"cap": "99"}) == 303
    assert json.loads((state / web.unlock.CAP_FILE).read_text())["daily_cap"] == 99
    cookie, _, _ = sign_in(port, "spender-token")  # Reveal shows the tab, Spend unlocks from it
    page = call(port, "GET", "/logins?q=corp.example&group=employees&n=1", cookie=cookie)[2]
    confirm = re.search(r'action="/logins/unlock".*?</form>', page, re.S).group(0)
    form = dict(re.findall(r'name="(\w+)" value="([^"]*)"', confirm))
    assert call(port, "POST", "/logins/unlock", form, cookie)[0] == 303


def test_roles_follow_opencti_groups_and_admins_hold_them_all():
    me = {"capabilities": [], "groups": {"edges": [{"node": {"name": "HEX703 Spend"}},
                                                   {"node": {"name": "Other"}}]}}  # fmt: skip
    assert web.opencti.roles(me) == {"spend"}
    assert web.opencti.roles({"capabilities": [{"name": "BYPASS"}]}) == {
        "admin", "search", "reveal", "spend", "budget"}  # fmt: skip
    assert web.opencti.roles({"name": "x"}) == frozenset()


def test_sign_in_says_when_opencti_does_not_answer(server):
    port, app, _, _ = server
    token, cookie = login_form(port)
    status, _, body = call(port, "POST", "/login", {"token": "down-token", "csrf": token}, cookie)
    assert status == 503 and "OpenCTI did not answer" in body and not app.sessions
    token, cookie = login_form(port)  # wrong credentials still say so
    status, _, body = call(port, "POST", "/login", {"token": "wrong", "csrf": token}, cookie)
    assert status == 401 and "did not accept" in body


def test_a_non_ascii_csrf_value_is_refused_not_a_crash(server):
    port, _, _, _ = server
    _, cookie = login_form(port)
    assert call(port, "POST", "/login", {"token": GOOD, "csrf": "\u00e9t\u00e9"}, cookie)[0] == 403
    cookie, _, _ = sign_in(port)
    assert call(port, "POST", "/add", {"csrf": "\u0645", "kind": "domain", "value": "x.example"},
                cookie)[0] == 403  # fmt: skip
