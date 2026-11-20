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
ADMIN = "admin-token"


class Api:
    def __init__(self, token, log):
        self.token, self.log = token, log
        self.stix_cyber_observable = self.identity = self.tool = self

    def query(self, q, v):
        self.log.append((self.token, q.split()[1].split("(")[0], v))
        if self.token not in (GOOD, ADMIN):
            return {"errors": [{"message": "auth"}]}
        if self.token == ADMIN and q.split()[1] == "Me":
            return {"data": {"me": {"name": "boss", "capabilities": [{"name": "BYPASS"}]}}}
        if q.split()[1].startswith("Guide"):  # connectors and live streams: admins only here
            if self.token != ADMIN:
                return {"errors": [{"message": "Forbidden"}]}
            return {"data": {
                "connectors": [{"name": "CVE", "active": False, "built_in": False},
                               {"name": "KEV", "active": True, "built_in": False},
                               {"name": "feed", "active": False, "built_in": True}],
                "streamCollections": {"edges": [
                    {"node": {"name": "hex703 alerting old", "stream_live": True}},
                    {"node": {"name": "hex703 alerting", "stream_live": False}}]}}}  # fmt: skip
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


def sign_in(port, user=GOOD):
    token, cookie = login_form(port)
    status, headers, _ = call(port, "POST", "/login", {"token": user, "csrf": token}, cookie)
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


def health_server(tmp_path, state, now=1000.0):
    path = tmp_path / "health.json"
    if state is not None:
        path.write_text(json.dumps(state))
    app = web.App(lambda token: Api(token, []), [], "en", 60, health_file=str(path),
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
        "Elasticsearch": "good", "Disk": "good"}  # fmt: skip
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
    assert "may have stopped" in body and "No open problems." in body
    assert body.count('class="card status good"') == 5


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
           "alert_lang": "en"}  # fmt: skip
    app = web.App(lambda token: Api(token, []), [], "en", 60, setup=cfg)
    srv = web.serve(app, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], chans, bot, restarted
    srv.shutdown()


def test_only_admins_see_and_use_setup(setup_server):
    port, chans, bot, restarted = setup_server
    cookie, csrf, _ = sign_in(port)  # an analyst, no BYPASS
    _, _, home = call(port, "GET", "/", cookie=cookie)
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
    _, _, home = call(port, "GET", "/", cookie=cookie)
    csrf = re.search(r'name="csrf" value="([^"]+)"', home).group(1)
    assert 'href="/setup"' in home and "owner" in home  # channel toggles come from the file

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
    assert "SETUP by boss: alert bot token replaced" in caplog.text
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


def test_guide_lists_every_step_with_commands_and_statuses(setup_server):
    port, _, _, _ = setup_server
    cookie, _, _ = sign_in(port, ADMIN)
    status, _, body = call(port, "GET", "/guide", cookie=cookie)
    assert status == 200 and 'href="/guide" class="on"' in body
    for step, commands in web.guide.STEPS:
        assert f'id="{step}"' in body
        assert all(web._e(c) in body for c in commands)
    assert "Not active: \u2068CVE\u2069" in body  # built-in feed skipped, KEV active
    assert "Live stream \u2068hex703 alerting\u2069 is stopped" in body  # exact name only
    assert ">Channels: \u20681\u2069<" in body  # log: only, so no bot token needed
    assert "The monitor has not reported" in body


def test_guide_for_an_analyst_says_what_their_account_cannot_check(setup_server):
    port, _, _, _ = setup_server
    cookie, _, _ = sign_in(port)
    _, _, home = call(port, "GET", "/", cookie=cookie)
    assert 'href="/guide"' in home  # every signed-in user, unlike Setup
    _, _, body = call(port, "GET", "/guide?lang=ar", cookie=cookie)
    no_right = web.t("settings.guide.status.no_right", "ar")
    assert body.count(no_right) == 2 and 'dir="rtl"' in body
    assert call(port, "GET", "/guide")[2].count('name="token"') == 1  # signed out: sign-in


def test_guide_monitor_status_follows_the_health_file(tmp_path):
    from service_settings import guide

    assert guide.monitor({"checked": 1000, "interval": 60}, 1100, 3)[0] == "good"
    assert guide.monitor({"checked": 1000, "interval": 60}, 1200, 3)[1].endswith("stale")
    assert guide.alerts(None)[0] == "unknown"
    ok, bot = tmp_path / "ok.env", tmp_path / "bot"
    ok.write_text("ALERT_CHANNEL_SOC=email:soc@example.org\n")
    bot.write_text("")  # no telegram: destination, so no bot token needed
    assert guide.alerts({"channels": str(ok), "bot": str(bot)})[:2] == (
        "good",
        "settings.guide.status.alerts",
    )
    ok.write_text("ALERT_CHANNEL_SOC=email:soc@example.org,telegram:-100\n")
    assert guide.alerts({"channels": str(ok), "bot": str(bot)})[0] == "bad"
    bad = tmp_path / "c.env"
    bad.write_text("ALERT_CHANNEL_X=pigeon:1\n")
    assert guide.alerts({"channels": str(bad), "bot": str(tmp_path / "none")})[1].endswith("broken")
