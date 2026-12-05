"""The HEX703 settings page (#34): watchlist terms and their alert rules, as OpenCTI labels,
and the stack's health as the monitor last saw it (#116).

Sign-in: the user's own OpenCTI email and password (sent to OpenCTI as HTTP Basic auth on each
call), or their OpenCTI API token; the page checks them with OpenCTI and then acts as that user,
with that user's rights. The credentials live only in this process's memory, tied to a random
session cookie (HttpOnly, SameSite=Strict); they are never written to disk or logs, and the
session ends after SETTINGS_SESSION_MINUTES. Every form carries the session's CSRF token. The
page is published on 127.0.0.1 only (compose).
"""

import base64
import html
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

from connector_leakradar import stix as lr_stix
from connector_leakradar.redact import redact, snippet
from hex_common import inventory, stix_import
from hex_common.i18n import LANGS, t
from hex_common.watchlist import KINDS, SEVERITIES, WATCH_LABEL
from service_alerting.channels import ChannelError
from service_settings import dashboard, leakradar, opencti, rules, setup, unlock
from service_settings.audit import Audit, AuditError
from service_settings.style import CSS, LOGO

log = logging.getLogger("service_settings")

MAX_BODY = 64 * 1024
TIMEOUT = 30  # seconds a connection may stay idle: a slow client cannot hold a thread for long
COOKIE = "hex703_settings"
LOGIN_COOKIE = "hex703_login"  # the sign-in form's own CSRF token (double submit)
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
    "form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class App:
    """State shared by the request handlers: sessions and settings."""

    def __init__(self, make_api, channels: list[str], lang: str, session_minutes: int,
                 clock=time.monotonic, hosts=("127.0.0.1", "localhost"),
                 health_file: str | None = None, wall=time.time,
                 setup: dict | None = None):  # fmt: skip
        self.make_api, self._channels, self.lang = make_api, sorted(channels), lang
        self.ttl, self.clock, self.hosts = session_minutes * 60, clock, set(hosts)
        self.health_file, self.wall = health_file, wall
        # Setup tab (#117): {"channels": file, "bot": file, "restart_url": url,
        # "containers": {service: container}, "alert_lang": ALERT_LANG}; None: no Setup tab
        self.setup = setup
        self.audit = Audit((setup or {}).get("state"))
        self.sessions = {}  # sid -> {api, id, name, admin, csrf, until, flash}
        self.lock = threading.Lock()

    @property
    def channels(self) -> list[str]:
        """Channel names for the alert toggles: from the channels file when there is one, so a
        channel added in Setup shows at once."""
        if not (self.setup and self.setup.get("channels")):
            return self._channels
        try:
            return sorted(setup.configured(self.setup["channels"]))
        except ChannelError:
            return []

    def session(self, sid: str | None) -> dict | None:
        """The live session for this cookie. Expired ones (each holds a user's token in its
        client) are dropped on every call, not only when their own cookie comes back."""
        now = self.clock()
        with self.lock:
            for old in [k for k, v in self.sessions.items() if v["until"] <= now]:
                del self.sessions[old]
            return self.sessions.get(sid or "")

    def end(self, sid: str | None) -> None:
        with self.lock:
            self.sessions.pop(sid or "", None)

    def sign_in(self, token: str = "", email: str = "", password: str = "") -> tuple[str, dict]:
        """make_api gets the Authorization header value: Basic (email, password) or Bearer."""
        if email and password:
            auth = "Basic " + base64.b64encode(f"{email}:{password}".encode()).decode()
        elif token and not (email or password):
            auth = "Bearer " + token
        else:
            raise ValueError("email and password, or a token")
        api = self.make_api(auth)
        user = opencti.me(api)  # raises when OpenCTI refuses the credentials
        sid = secrets.token_urlsafe(32)
        s = {
            "api": api,
            "id": user["id"],
            "name": user.get("name") or user.get("user_email"),
            "admin": opencti.is_admin(user),
            "roles": opencti.roles(user),
            "csrf": secrets.token_urlsafe(32),
            "until": self.clock() + self.ttl,
            "flash": None,
        }
        with self.lock:
            self.sessions[sid] = s
        return sid, s


def _e(value) -> str:
    return html.escape(str(value), quote=True)


TABS = (("/health", "settings.tab.health"), ("/watchlist", "settings.watchlist"))


def same(given: str, expected: str) -> bool:
    """A constant-time compare that never raises: str compare_digest refuses non-ASCII (#198)."""
    return secrets.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


# The role each action needs (opencti.GROUPS, #195); any other action is for admins only.
ACTION_ROLE = {"search": "search", "search.save": "search",
               "logins.view": "reveal", "/logins/save": "reveal", "post.reveal": "reveal",
               "/logins/unlock": "spend",
               "/logins/cap": "budget", "/logins/repair": "budget"}  # fmt: skip
TAB_ROLE = {"/search": "search", "/logins": "reveal"}  # other ADMIN_TABS: admins only
ADMIN_TABS = (
    ("/search", "settings.tab.search"),
    ("/logins", "settings.tab.logins"),
    ("/backups", "settings.tab.backups"),
    ("/upgrade", "settings.tab.upgrade"),
    ("/setup", "settings.tab.setup"),
)


def page(lang: str, title: str, body: str, s: dict | None = None, tab: str = "",
         refresh: int = 0, keep: str = "") -> str:  # fmt: skip
    """`refresh`: load `tab` again after so many seconds, without the query of this time.
    `keep`: what the language link keeps of it."""
    rtl = lang == "ar"
    other = "en" if rtl else "ar"
    side = f'<a href="?lang={other}{keep}">{_e(t("settings.lang_other", lang))}</a>'
    nav = ""
    if s:
        mine = s.get("roles") or ()
        tabs = TABS + tuple(x for x in ADMIN_TABS if TAB_ROLE.get(x[0], "admin") in mine)

        def pill(group) -> str:  # the pages people use, then the admin ones (#186)
            links = "".join(f'<a href="{p}"{' class="on" aria-current="page"' if p == tab else ""}>'
                            f"{_e(t(key, lang))}</a>" for p, key in group)  # fmt: skip
            return f'<div class="pill">{links}</div>' if links else ""

        nav = (
            '<nav class="tabs">'
            + pill(x for x in tabs if x in TABS or x[0] in TAB_ROLE)
            + pill(x for x in tabs if x not in TABS and x[0] not in TAB_ROLE)
            + "</nav>"
        )
        side += (f'<span>{_e(s["name"])}</span><form method="post" action="/logout">'
                 f'<input type="hidden" name="csrf" value="{_e(s["csrf"])}">'
                 f'<button class="btn-ghost">{_e(t("settings.sign_out", lang))}</button>'
                 "</form>")  # fmt: skip
    reload = f'<meta http-equiv="refresh" content="{refresh};url={tab}">' if refresh else ""
    return f"""<!doctype html><html lang="{lang}" dir="{"rtl" if rtl else "ltr"}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light">{reload}
<title>{_e(title)}</title><style>{CSS}</style>
</head><body><header class="top"><div class="brand">{LOGO}<span>HEX703</span>
<small>{_e(t("settings.subtitle", lang))}</small></div>{nav}<div class="side">{side}</div>
</header>{body}</body></html>"""


def login_page(lang: str, login_csrf: str, error: str = "") -> str:
    err = f'<p class="err">{_e(error)}</p>' if error else ""
    body = f"""<div class="login"><div class="card"><div class="mark">{LOGO}</div>
<h1>{_e(t("settings.login.title", lang))}</h1>
<p class="lead">{_e(t("settings.login.help", lang))}</p>
{err}<form method="post" action="/login"><input type="hidden" name="csrf" value="{_e(login_csrf)}">
<label class="field" for="email">{_e(t("settings.login.email", lang))}</label>
<input id="email" type="email" name="email" autocomplete="username">
<label class="field" for="password">{_e(t("settings.login.password", lang))}</label>
<input id="password" type="password" name="password" autocomplete="current-password">
<details><summary>{_e(t("settings.login.use_token", lang))}</summary>
<label class="field" for="token">{_e(t("settings.login.token", lang))}</label>
<input id="token" type="password" name="token" autocomplete="off"></details>
<button class="btn">{_e(t("settings.login.submit", lang))}</button></form>
<p class="note">{_e(t("settings.login.note", lang))}</p></div></div>"""
    return page(lang, t("settings.title", lang), body)


def _flash(s: dict) -> str:
    """The message of the last action, shown once."""
    flash, s["flash"] = s["flash"], None
    if not flash:
        return ""
    kind, text = flash
    return f'<p class="{"err" if kind == "err" else "msg"}" role="status">{_e(text)}</p>'


def terms_page(app: App, s: dict, lang: str, terms: list[dict]) -> str:
    csrf = _e(s["csrf"])
    msg = _flash(s)
    kinds = "".join(f'<option value="{k}">{_e(t("report.kind." + k, lang))}</option>'
                    for k in KINDS.values())  # fmt: skip
    add = f"""<section class="card"><h2>{_e(t("settings.add.title", lang))}</h2>
<form method="post" action="/add" class="add"><input type="hidden" name="csrf" value="{csrf}">
<div><label class="field" for="kind">{_e(t("settings.col.kind", lang))}</label>
<select id="kind" name="kind">{kinds}</select></div>
<div><label class="field" for="value">{_e(t("settings.col.term", lang))}</label>
<input id="value" type="text" name="value" maxlength="{rules.MAX_VALUE}" required
placeholder="{_e(t("settings.add.value", lang))}"></div>
<button class="btn">{_e(t("settings.add.submit", lang))}</button></form></section>"""
    cards = []
    for term in terms:
        labels = {v.lower() for v in term["labels"]}
        chips = (
            "".join(
                f'<label class="chip"><input type="checkbox" name="alert" value="{_e(c)}"'
                f"{' checked' if f'alert:{c}' in labels else ''}><span>{_e(c)}</span></label>"
                for c in app.channels
            )
            or f'<span class="hint">{_e(t("settings.no_channels", lang))}</span>'
        )
        sev = next((v.split(":", 1)[1] for v in labels if v.startswith("severity:")), "medium")
        sev = sev if sev in SEVERITIES else "medium"  # a hand-set label we do not know
        sevs = "".join(f'<option value="{x}"{" selected" if x == sev else ""}>'
                       f'{_e(t("alert.sev." + x, lang))}</option>' for x in SEVERITIES)  # fmt: skip
        score = next((v.split(":", 1)[1] for v in labels if v.startswith("min-score:")), "")
        others = sorted(
            v for v in term["labels"] if v.lower() != WATCH_LABEL and not rules.is_rule(v)
        )
        tags = "".join(f'<span class="badge">{_e(o)}</span>' for o in others)
        sev_badge = (
            f'<span class="badge sev sev-{_e(sev)}">{_e(t("alert.sev." + sev, lang))}</span>'
        )
        tid = _e(term["id"])
        cards.append(f"""<article class="card term"><div class="term-head">
<span class="badge">{_e(t("report.kind." + term["kind"], lang))}</span>
<span class="term-value">{_e(term["value"])}</span>{sev_badge}<div class="tags">{tags}</div>
<form method="post" action="/unwatch" class="unwatch">
<input type="hidden" name="csrf" value="{csrf}"><input type="hidden" name="id" value="{tid}">
<button class="btn-danger small">{_e(t("settings.unwatch", lang))}</button></form></div>
<form method="post" action="/term" class="rules"><input type="hidden" name="csrf" value="{csrf}">
<input type="hidden" name="id" value="{tid}">
<div role="group" aria-label="{_e(t("settings.col.rules", lang))}">
<span class="field">{_e(t("settings.col.rules", lang))}</span><div class="chips">{chips}</div></div>
<div><label class="field" for="sev-{tid}">{_e(t("settings.severity", lang))}</label>
<select id="sev-{tid}" name="severity">{sevs}</select></div>
<div><label class="field" for="score-{tid}">{_e(t("settings.min_score", lang))}</label>
<input id="score-{tid}" type="number" name="min_score" min="0" max="100" value="{_e(score)}"
placeholder="0-100"></div>
<button class="btn">{_e(t("settings.save", lang))}</button></form>
</article>""")
    listing = ('<div class="stack">' + "".join(cards) + "</div>" if cards
               else f'<div class="card empty">{_e(t("settings.empty", lang))}</div>')  # fmt: skip
    alerting = sum(any(v.lower().startswith("alert:") for v in x["labels"]) for x in terms)
    cls, line = (("good", t("settings.watch.headline", lang, n=len(terms), m=alerting)) if terms
                 else ("unknown", t("settings.empty", lang)))  # fmt: skip
    # #287: the state as headline; the terms wide, adding a term beside them
    body = f"""<main class="wide">{msg}<div class="list-head top-head">
<h1>{_e(t("settings.watchlist", lang))}</h1></div>
<div class="page-head"><div><p class="headline {cls}">{_e(line)}</p>
<p class="hint">{_e(t("settings.help", lang))}</p></div></div>
<div class="split"><div><div class="list-head">
<h2>{_e(t("settings.list.title", lang, n=len(terms)))}</h2></div>{listing}</div>
<div class="col">{add}</div></div></main>"""
    return page(lang, t("settings.title", lang), body, s, "/watchlist")


# check group -> (key of "could not check", key prefix of its problems); keys from health.py
GROUPS = {
    "settings.health.group.containers": ("docker", "container:"),
    "settings.health.group.connectors": ("opencti", ("connector:", "run:")),  # run: #307
    "settings.health.group.queues": ("opencti", "queue:"),
    "settings.health.group.elastic": ("elastic", "elastic:status"),
    "settings.health.group.disk": ("elastic", "elastic:disk"),
    "settings.health.group.backup": ("backup", "backup"),
    "settings.health.group.alerts": ("outbox", "outbox"),
}
REFRESH = 60  # seconds: the Health tab loads itself again, the monitor checks as often
STALE_CHECKS = 3  # no check for this many intervals: the monitor may have stopped


def read_health(path: str | None) -> dict | None:
    """The monitor's last state (services/alerting health.py), or None when there is none."""
    try:
        return json.loads(Path(path).read_text()) if path else None
    except (OSError, ValueError):
        return None


def _iso(value) -> str:
    """Isolated from the text around it, so a Latin date or Docker status keeps its order in
    Arabic (right to left)."""
    return f"\u2068{value}\u2069"


def _when(ts) -> str:
    return _iso(time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts)) if ts else "?")


def _say(item: dict, lang: str) -> str:
    try:
        return t(item["text"], lang, **{k: _iso(v) for k, v in item.get("values", {}).items()})
    except (KeyError, TypeError, ValueError):  # a text this version does not know
        return str(item.get("key", "?"))


def _optional(part, *args) -> str:
    """A section that a file of another shape breaks is left out: the problems must show."""
    try:
        return part(*args)
    except (LookupError, ArithmeticError, TypeError, ValueError, AttributeError) as e:
        log.error("health file: %s not shown: %s", part.__name__, type(e).__name__)
        return ""


CORE = {"opencti", "worker", "elasticsearch", "minio", "rabbitmq", "redis"}
CONNECTOR_SERVICE = {  # OpenCTI's name of a connector -> its container, for what it does
    "AlienVault": "connector-otx", "CISA Known Exploited Vulnerabilities": "connector-kev",
    "First EPSS": "connector-epss", "LeakRadar dark web": "connector-leakradar-darkweb",
    "MITRE ATT&CK": "connector-mitre", "NIST NVD CVE": "connector-cve",
    "OpenCTI Datasets": "connector-datasets", "Ransomware Connector": "connector-ransomware",
    "VirusTotal": "connector-virustotal",
}  # fmt: skip


def _what(service: str, lang: str) -> str:
    """What a container is for, shown when the mouse rests on it (#284)."""
    try:
        return t(f"dash.what.{service}", lang)
    except KeyError:  # one this version does not describe
        return t("dash.what.unknown", lang)


def _parts(parts: dict, keys: set, lang: str, stale: bool) -> str:
    """Every container and connector the monitor watches (#185), as tiles grouped by role; each
    says what it does on hover or keyboard focus (#284). `keys`: the open problems."""
    if not parts:
        return ""

    def box(key: str, name: str, note: str, what: str) -> str:
        cls = "unknown" if stale else "bad" if key in keys else "good"
        state = t(f"settings.health.part.{cls}", lang)
        return (f'<li class="box {cls}" tabindex="0"><span class="dot" aria-hidden="true"></span>'
                f'<span class="box-name">{_e(_iso(name))}</span>'
                f'<span class="box-note">{_e(note)}</span><span class="state">{_e(state)}</span>'
                f'<span class="tip" role="tooltip">{_e(what)}</span></li>')  # fmt: skip

    def grid(boxes: list[str]) -> str:
        return f'<ul class="boxes">{"".join(boxes)}</ul>'

    def section(title: str, body: str | None) -> str:
        body = (
            f'<p class="hint">{_e(t("settings.health.unknown", lang))}</p>'
            if body is None
            else body
        )
        return f'<section class="card"><h2>{_e(t(title, lang))}</h2>{body}</section>'

    found, nodes = parts["containers"], parts["connectors"]
    boxes = None
    if found is not None:
        names = dashboard.short([c["name"] for c in found])
        roles: dict[str, list[str]] = {"core": [], "feeds": [], "ours": []}
        for c in found:
            name = names[c["name"]]
            service = name[:-2] if name[-2:-1] == "-" and name[-1:].isdigit() else name
            role = ("core" if service in CORE else "feeds" if service.startswith("connector-")
                    else "ours")  # fmt: skip
            shown = name.removeprefix("connector-")  # its group already says so
            roles[role].append(
                box(f"container:{c['name']}", shown, _iso(c["status"]), _what(service, lang))
            )
        boxes = "".join(f'<h3 class="role">{_e(t("dash.role." + r, lang))}</h3>{grid(b)}'
                        for r, b in roles.items() if b)  # fmt: skip
    if nodes is not None:
        nodes = [n for n in nodes if not n["built_in"] or n["queue"]]  # idle feeds say nothing
    lines = None if nodes is None else grid([
        box(next((k for k in (f"queue:{n['name']}", f"run:{n['name']}") if k in keys),
                 f"connector:{n['name']}"),
            n["name"], t("settings.health.queued", lang, n=_iso(n["queue"])),
            _what(CONNECTOR_SERVICE.get(n["name"], "connector"), lang))
        for n in nodes
    ])  # fmt: skip
    return section("settings.health.group.containers", boxes) + section(
        "settings.health.group.connectors", lines)  # fmt: skip


def health_page(s: dict, lang: str, state: dict | None, now: float, still: bool = False) -> str:
    reload, keep = (0, "&amp;still=1") if still else (REFRESH, "")
    to, key = ("/health", "start") if still else ("/health?still=1", "stop")
    live = "" if still else " live"  # the tag pulses while the tab loads itself again
    link = f'<a class="reload tag{live}" href="{to}">{_e(t("dash.refresh." + key, lang))}</a>'

    def body_of(content: str) -> str:
        return f"""<main class="wide"><div class="list-head top-head"><h1>
{_e(t("settings.health.title", lang))}</h1>{link}</div>{content}</main>"""

    if not state:
        content = f'<div class="card empty">{_e(t("settings.health.none", lang))}</div>'
        return page(lang, t("settings.title", lang), body_of(content), s, "/health", reload, keep)
    interval = state.get("interval") or 60
    checked = state.get("checked") or 0
    problems = state.get("problems") or []
    head = f'<p class="lead">{_e(t("settings.health.help", lang, n=interval))} '
    head += f"{_e(t('settings.health.checked', lang, time=_when(checked)))}</p>"
    stale = now - checked > STALE_CHECKS * interval
    if stale:
        head += f'<p class="err">{_e(t("settings.health.stale", lang, time=_when(checked)))}</p>'
    keys = {p["key"] for p in problems}
    parts = state.get("parts") or {}  # {}: a monitor from before #185
    if not isinstance(parts, dict):
        parts = {}
    unread = {"settings.health.group.backup": "backup", "settings.health.group.alerts": "waiting"}
    cards = []
    for name, (down, prefix) in GROUPS.items():
        n = sum(k.startswith(prefix) for k in keys)
        if stale:  # nobody looked since: neither good nor bad
            cls, text = "unknown", t("settings.health.unknown", lang)
        elif n:
            cls, text = "bad", t("settings.health.problems", lang, n=n)
        elif down in keys:  # Docker, OpenCTI or Elasticsearch not answering: red, not unknown
            cls, text = "bad", t("settings.health.unreachable", lang)
        elif name in unread and parts.get(unread[name]) is None:
            cls, text = "unknown", t("settings.health.unknown", lang)
        else:
            cls, text = "good", t("settings.health.ok", lang)
        cards.append(f'<div class="card status {cls}"><span class="dot"></span><div>'
                     f'<div class="status-name">{_e(t(name, lang))}</div>'
                     f'<div class="status-text">{_e(text)}</div></div></div>')  # fmt: skip
    rows = []
    for p in problems:
        sev = p.get("severity") if p.get("severity") in SEVERITIES else "high"
        pending = f'<span class="hint">{_e(t("settings.health.pending", lang))}</span>'
        code = f'<span class="code">{_e(p["code"])}</span>' if p.get("code") else pending
        since = t("settings.health.since", lang, time=_when(p.get("since")))
        rows.append(f'<li><span class="badge sev sev-{sev}">{_e(t("alert.sev." + sev, lang))}'
                    f'</span>{code}<span class="what">{_e(_say(p, lang))}</span>'
                    f'<span class="hint">{_e(since)}</span></li>')  # fmt: skip
    gone = [f'<li><span class="code">{_e(r.get("code") or "")}</span><span class="what">'
            f'{_e(_say(r, lang))}</span><span class="hint">'
            f'{_e(t("settings.health.recovered_at", lang, time=_when(r.get("at"))))}</span></li>'
            for r in state.get("recovered") or []]  # fmt: skip
    none_key = "settings.health.unknown" if stale else "settings.health.none_open"
    none_open = f'<p class="hint">{_e(t(none_key, lang))}</p>'
    none_gone = f'<p class="hint">{_e(t("settings.health.none_recovered", lang))}</p>'
    if stale:
        hero = dashboard.hero("unknown", t("dash.hero.unknown", lang),
                              t("settings.health.stale", lang, time=_when(checked)))  # fmt: skip
    elif problems:
        first = "; ".join(_say(p, lang) for p in problems[:3])
        hero = dashboard.hero("bad", t("dash.hero.bad", lang, n=_iso(len(problems))), first)
    else:
        hero = dashboard.hero("good", t("dash.hero.good", lang), t("dash.hero.good.text", lang))
    history, hours = state.get("history") or [], state.get("hours") or []
    groups = [(name.rsplit(".", 1)[1], t(name, lang)) for name in GROUPS]
    gauges = _optional(dashboard.gauges, parts, keys, lang, stale)
    tiles = _optional(dashboard.tiles, parts, keys, now, lang, stale)
    week = _optional(dashboard.week, groups, hours, now, lang)
    charts = _optional(dashboard.charts, history, parts, now, lang, stale)
    usage = _optional(dashboard.usage, parts, lang, stale)
    listed = _optional(_parts, parts, keys, lang, stale)
    content = f"""{hero}{head}{gauges}{tiles}<div class="pair">
<section class="card"><h2>{_e(t("settings.health.open", lang))}</h2>
{'<ul class="events">' + "".join(rows) + "</ul>" if rows else none_open}</section>
<section class="card"><h2>{_e(t("settings.health.recovered", lang))}</h2>
{'<ul class="events">' + "".join(gone) + "</ul>" if gone else none_gone}</section></div>
{week}{charts}{usage}
<h2 class="after">{_e(t("dash.details", lang))}</h2>
<div class="statuses">{"".join(cards)}</div>{listed}"""
    return page(lang, t("settings.title", lang), body_of(content), s, "/health", reload, keep)


def leakradar_card(key_file: str | None, hidden: str, tx) -> str:
    """Monitors with their on/off switch, points left, and the key (#137). Read from LeakRadar
    on each view; if it cannot be reached the card says so and the rest of the page works."""
    if not key_file:
        return ""
    key = leakradar.read_key(key_file)
    pill = ("good", "settings.setup.leakradar_key_set") if key else (
        "bad", "settings.setup.leakradar_key_unset")  # fmt: skip
    state = ""
    if key:
        try:
            found, left = leakradar.monitors(key), leakradar.points(key)
        except leakradar.LeakRadarError as e:
            state = f'<p class="err">{tx("settings.setup.leakradar_error", error=e)}</p>'
        else:
            rows = []
            for m in found:
                on = bool(m.get("is_active"))
                auto = tx("settings.setup.leakradar_auto_unlock")
                warn = (
                    f'<span class="status-pill bad">{auto}</span>' if m.get("auto_unlock") else ""
                )
                rows.append(f"""<form method="post" action="/setup/leakradar/monitor" class="chan">
{hidden}<input type="hidden" name="id" value="{_e(m.get("id"))}">
<input type="hidden" name="name" value="{_e(m.get("label") or m.get("id"))}">
<span class="term-value">{_e(m.get("label") or m.get("id"))}</span>
<span class="hint">{_e(m.get("type"))} · {_e(m.get("dataset"))}</span>
<span class="status-pill {"good" if on else "bad"}">{tx("settings.setup.leakradar_on" if on
else "settings.setup.leakradar_off")}</span>{warn}
<button class="btn" name="on" value="{"0" if on else "1"}">{tx("settings.setup.leakradar_switch_off"
if on else "settings.setup.leakradar_switch_on")}</button></form>""")  # fmt: skip
            none = f'<p class="hint">{tx("settings.setup.leakradar_none")}</p>'
            state = (f'<p>{tx("settings.setup.leakradar_points", n=left)}</p>'
                     f'<div class="stack">{"".join(rows) or none}</div>')  # fmt: skip
        state += f"""<form method="post" action="/setup/leakradar/watch" class="add">{hidden}
<div class="wide"><label class="field" for="lrwatch">{tx("settings.setup.leakradar_watch")}</label>
<input id="lrwatch" type="text" name="term" minlength="2" maxlength="254" required></div>
<button class="btn">{tx("settings.setup.leakradar_watch_add")}</button></form>"""
    return f"""<section class="card"><h2>{tx("settings.setup.leakradar")}</h2>
<p class="hint">{tx("settings.setup.leakradar_help")}</p>
<p><span class="status-pill {pill[0]}">{tx(pill[1])}</span></p>{state}
<form method="post" action="/setup/leakradar/key" class="add">{hidden}
<div class="wide"><label class="field" for="lrkey">{tx("settings.setup.leakradar_key_new")}</label>
<input id="lrkey" type="password" name="key" autocomplete="off" required></div>
<button class="btn">{tx("settings.setup.leakradar_key_replace")}</button></form></section>"""


POST_FIELDS = ("author", "source_name", "target", "published_at", "ingested_at", "source_ref")


def post_page(s: dict, lang: str, post: dict | None, error: str = "") -> str:
    """One dark web post in full (#143). Shown, never stored; the link is text, not a link, so
    nobody lands on a forum by a stray click."""
    if post is None:
        body = f'<section class="card"><p class="err">{_e(error)}</p></section>'
        return page(lang, t("settings.post.title", lang), body, s)
    rows = "".join(
        f"<dt>{t('settings.post.' + f, lang)}</dt><dd>{_e(post[f])}</dd>"
        for f in POST_FIELDS if post.get(f) not in (None, "")
    )  # fmt: skip
    body = f"""<section class="card"><h2>{_e(post.get("title") or post.get("id"))}</h2>
<p class="err">{t("settings.post.warning", lang)}</p><dl class="facts">{rows}</dl>
<pre style="white-space:pre-wrap;overflow-wrap:anywhere">{_e(post.get("content") or "")}</pre>
</section>"""
    return page(lang, t("settings.post.title", lang), body, s)


SEARCH_FIELDS = ("author", "source_name", "target", "published_at", "source_ref")


def _post_card(post: dict, lang: str) -> str:
    """One search result, redacted, with a link to its full post."""
    rows = ""
    for f in SEARCH_FIELDS:
        if post.get(f) not in (None, ""):
            value = lr_stix.bare_url(post[f]) if f == "source_ref" else redact(str(post[f]))
            rows += f"<dt>{_e(t('settings.post.' + f, lang))}</dt><dd>{_e(value)}</dd>"
    link = ""
    if post.get("id"):
        href = "/leakradar/post?id=" + quote(str(post["id"]), safe="")
        link = f'<p><a href="{href}">{_e(t("settings.search.full_post", lang))}</a></p>'
    title = _e(redact(str(post.get("title") or "")))
    text = _e(snippet(post.get("content") or "", 600))
    return (
        f'<section class="card"><h2>{title}</h2><dl class="facts">{rows}</dl>'
        f"<p>{text}</p>{link}</section>"
    )


OPTION_LABELS = {  # select value -> text key (#176)
    "field": {"all": "settings.search.field.all", "title": "settings.search.field.title",
              "content": "settings.search.field.content", "author": "settings.search.field.author"},
    "sort": {"indexed": "settings.search.sort.indexed",
             "published": "settings.search.sort.published"},
    "count": {"25": "settings.search.count.25", "100": "settings.search.count.100",
              "250": "settings.search.count.250", "all": "settings.search.count.all"},
}  # fmt: skip


def _select(name: str, value: str, tx) -> str:
    options = "".join(
        f'<option value="{k}"{" selected" if k == value else ""}>{tx(key)}</option>'
        for k, key in OPTION_LABELS[name].items())  # fmt: skip
    return f'<select id="{name}" name="{name}">{options}</select>'


def _options_form(search, sources: list[str], tx) -> str:
    """Where to look, dates, forums, sort and how many to save (#176)."""
    v = search or leakradar.Search("x")
    forums = "".join(
        f'<label class="chip"><input type="checkbox" name="source" value="{_e(f)}"'
        f'{" checked" if f in v.sources else ""}><span>{_e(f)}</span></label>'
        for f in sources)  # fmt: skip
    if forums:
        forums = (f'<div class="wide"><span class="field">{tx("settings.search.forums")}</span>'
                  f'<div class="row">{forums}</div></div>')  # fmt: skip
    return f"""<div><label class="field" for="field">{tx("settings.search.in")}</label>
{_select("field", v.field, tx)}</div>
<div><label class="field" for="from">{tx("settings.search.from")}</label>
<input id="from" type="date" name="from" value="{_e(v.date_from)}"></div>
<div><label class="field" for="to">{tx("settings.search.to")}</label>
<input id="to" type="date" name="to" value="{_e(v.date_to)}"></div>
<div><label class="field" for="sort">{tx("settings.search.sort")}</label>
{_select("sort", v.sort, tx)}</div>
<div><label class="field" for="count">{tx("settings.search.count")}</label>
{_select("count", v.count, tx)}</div>{forums}"""


def _hidden_search(search) -> str:
    """The search again, for the Save form."""
    fields = [
        ("q", search.query),
        ("field", search.field),
        ("from", search.date_from),
        ("to", search.date_to),
        ("sort", search.sort),
        ("count", search.count),
    ]
    fields += [("source", x) for x in search.sources]
    return "".join(f'<input type="hidden" name="{n}" value="{_e(v)}">' for n, v in fields)


def _job_line(job: dict | None, tx) -> str:
    """The background save's progress (#176)."""
    if not job:
        return ""
    q, done = job["q"], job["done"]
    if job["state"] == "running":
        text, kind = tx("settings.search.job.running", q=q, done=done, total=job["total"]), "msg"
    elif job["state"] == "failed":
        text, kind = tx("settings.search.job.failed", q=q, done=done, error=job["error"]), "err"
    else:
        text, kind = tx("settings.search.job.done", q=q, done=done), "msg"
    if job.get("lost"):  # OpenCTI did not take some objects: never shown as a plain success
        text, kind = text + " " + tx("settings.search.job.not_taken", n=job["lost"]), "err"
    return f'<p class="{kind}">{text}</p>'


def search_page(s: dict, lang: str, search, found: dict | None, error: str = "",
                sources: list[str] = (), points: int | None = None) -> str:  # fmt: skip
    """The dark web Search tab (#161, #176). Posts are previewed redacted; each links
    to its full post. Save stores the chosen number of posts, one Report each (#174)."""

    def tx(key: str, **kw) -> str:
        return _e(t(key, lang, **kw))

    query = search.query if search else ""
    job = _job_line(s.get("save_job"), tx)
    form = f"""<section class="card"><form method="get" action="/search" class="add">
<div class="wide"><label class="field" for="q">{tx("settings.search.query")}</label>
<input id="q" type="text" name="q" value="{_e(query)}" minlength="2" maxlength="254" required></div>
<button class="btn">{tx("settings.search.submit")}</button>
{_options_form(search, list(sources), tx)}</form></section>"""
    posts = (found or {}).get("items") or []
    cls, line, notes, action = "unknown", tx("settings.search.start"), "", ""
    if error:
        cls, line = "bad", _e(error)
    elif found is not None and not posts:
        line = tx("settings.search.none", q=query)
    elif posts:
        total = found.get("total", len(posts))
        cls, line = "good", tx("settings.search.total", n=total, shown=len(posts), q=query)
        notes = tx("settings.search.cost", n=search.wanted(total),
                   points="?" if points is None else points)  # fmt: skip
        action = f"""<form method="post" action="/search/save">
<input type="hidden" name="csrf" value="{_e(s["csrf"])}">{_hidden_search(search)}
<button class="btn">{tx("settings.search.save_n", n=search.wanted(total))}</button></form>"""
    notes = f'<p class="hint">{notes or tx("settings.search.help")}</p>'
    # #287: the result as headline with Save beside it; posts wide, the search beside them
    body = f"""<main class="wide">{_flash(s)}{job}<div class="list-head top-head">
<h1>{tx("settings.search.title")}</h1></div>
<div class="page-head"><div><p class="headline {cls}">{line}</p>{notes}</div>
<div class="row">{action}</div></div>"""
    if posts:
        cards = "".join(_post_card(post, lang) for post in posts)
        body += f'<div class="split"><div class="stack">{cards}</div>'
        body += f'<div class="col">{form}</div></div>'
    else:
        body += form
    running = (s.get("save_job") or {}).get("state") == "running"  # follows itself (#183)
    return page(lang, t("settings.search.title", lang), body + "</main>", s, "/search",
                refresh=SAVE_REFRESH if running else 0)  # fmt: skip


SAVE_REFRESH = 10  # seconds: the Search tab reloads itself while a save runs (#183)


def save_plan(key: str, search) -> tuple[dict, int]:
    """The first page of a save and how many posts it will store; refused when nothing (#183)."""
    first = leakradar.dark_web_search(key, search, 1, leakradar.SAVE_PAGE)
    want = search.wanted(first.get("total", len(first["items"])))
    if not first["items"] or not want:
        raise rules.FormError("settings.search.nothing_to_save")
    return first, want


def save_search(api, key: str, search, reveal: str, job: dict, keep_going=lambda: True,
                plan: tuple[dict, int] | None = None) -> int:  # fmt: skip
    """Store a search in OpenCTI as the signed-in user: the word as an observable and each post
    as its own Report (#174, never duplicated), up to the chosen number, a page at a time.
    A post the search returned truncated is read in full first. `job` shows the progress;
    `plan` is save_plan's answer when the caller already asked (the total shows at once)."""
    first, want = plan or save_plan(key, search)
    job["total"] = want
    obs = lr_stix.observable(search.query)
    found, page_no = first, 1
    while job["done"] < want and found["items"]:
        if not keep_going():  # signed out, session over or no longer an admin: stop here
            raise rules.FormError("settings.search.job.stopped")
        posts = [p for p in found["items"] if p.get("id")][: want - job["done"]]
        posts = [leakradar.post(key, str(p["id"])) if p.get("truncated") else p for p in posts]
        reports = [lr_stix.post_report(p, [obs.id], reveal) for p in posts]
        lost = stix_import.import_bundle(api, lr_stix.bundle([obs, *reports]))
        job["lost"] = job.get("lost", 0) + len(lost)  # shown on the tab (#189)
        job["done"] += len(reports)
        if job["done"] >= want or len(found["items"]) < leakradar.SAVE_PAGE:
            break  # enough, or the last page
        page_no += 1
        found = leakradar.dark_web_search(key, search, page_no, leakradar.SAVE_PAGE)
    return job["done"]


SNAPSHOT = "inventory.json"  # the Upgrade check's saved snapshot, in the settings volume (#167)


def read_snapshot(state_dir: str) -> dict | None:
    """The saved snapshot, or None when missing or not of the expected shape."""
    try:
        with open(os.path.join(state_dir, SNAPSHOT), encoding="utf-8") as f:
            snap = json.load(f)
    except (OSError, ValueError):
        return None
    shape = isinstance(snap, dict) and all(
        k in snap for k in ("taken", "version", "lists", "counts")
    )
    return snap if shape else None


def save_snapshot(state_dir: str, data: dict) -> None:
    """Written 600 and swapped in whole: it lists user e-mails."""
    fd, partial = tempfile.mkstemp(dir=state_dir, prefix=".inventory-")  # 600, its own name
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(partial, os.path.join(state_dir, SNAPSHOT))
    except BaseException:
        os.unlink(partial)
        raise


def inventory_card(state_dir: str | None, s: dict, hidden: str, tx) -> str:
    """Upgrade check (#167): save what we set up inside OpenCTI before an upgrade, compare
    after. The last comparison is shown once, problems first."""
    if not state_dir:
        return ""
    snap = read_snapshot(state_dir)
    status = (tx("settings.setup.inventory_saved", when=snap["taken"], version=snap["version"])
              if snap else tx("settings.setup.inventory_none"))  # fmt: skip
    result = ""
    rows = s.pop("inventory_rows", None)
    if rows is not None:
        changed = sorted((r for r in rows if r["status"] != "same"),
                         key=lambda r: r["status"] not in inventory.PROBLEMS)  # fmt: skip
        lost = sum(r["status"] in inventory.PROBLEMS for r in rows)
        head = (
            tx("settings.setup.inventory_lost", n=lost)
            if lost
            else tx("settings.setup.inventory_ok")
        )
        items = "".join(
            f'<li{' class="err"' if r["status"] in inventory.PROBLEMS else ""}>'
            f"{tx('settings.setup.inventory_status.' + r['status'])} · {_e(r['section'])}: "
            f"{_e(r['detail'])}</li>" for r in changed)  # fmt: skip
        same = tx("settings.setup.inventory_same", n=sum(r["status"] == "same" for r in rows))
        result = (f'<p class="{"err" if lost else "msg"}">{head}</p><ul>{items}</ul>'
                  f'<p class="hint">{same}</p>')  # fmt: skip
    return f"""<section class="card"><h2>{tx("settings.setup.inventory")}</h2>
<p class="hint">{tx("settings.setup.inventory_help")}</p><p>{status}</p><div class="row">
<form method="post" action="/upgrade/snapshot/save">{hidden}
<button class="btn">{tx("settings.setup.inventory_save")}</button></form>
<form method="post" action="/upgrade/snapshot/compare">{hidden}
<button class="btn">{tx("settings.setup.inventory_compare")}</button></form></div>
{result}</section>"""


LOGIN_PAGE = 25  # logins listed per search
LOGIN_SAVE = 500  # logins one save stores at most
_BOUGHT = threading.Lock()  # a view must not drop what an unlock just put there


def _logins_search(target: str, group: str, key: str, cap: int, spent: int, hidden: str, tx,
                   page_no: int = 1, n: str = "", s: dict | None = None) -> str:  # fmt: skip
    """Counts, the cost of unlocking, the Unlock and Save forms, and the logins (#178). With `n`
    the Unlock form becomes a confirm form whose one-time nonce the spend consumes (#187)."""
    kind = unlock.target_kind(target)
    points, out = leakradar.points(key), ""
    if kind == "domain":
        c = unlock.counts(key, target)
        line = tx("settings.logins.counts", employees=c["employees"], customers=c["customers"],
                  third_parties=c["third_parties"])  # fmt: skip
        out += f'<section class="card"><p>{line}</p></section>'
    found = unlock.logins(key, target, group, page_no, LOGIN_PAGE)
    locked = unlock.locked(found)
    most = min(locked, max(0, cap - spent), points)
    query = (f'<input type="hidden" name="q" value="{_e(target)}">'
             f'<input type="hidden" name="group" value="{_e(group)}">')  # fmt: skip
    ask = hidden + query
    if cap == 0:
        unlock_form = f'<p class="err">{tx("settings.logins.off")}</p>'
    elif n.isascii() and n.isdigit() and 1 <= int(n) <= most and s is not None:
        nonce = secrets.token_urlsafe(16)
        s["unlock_confirm"] = {"nonce": nonce, "q": target, "group": group, "n": int(n)}
        what = tx(GROUP_LABELS[group]) if kind == "domain" and group in GROUP_LABELS else ""
        unlock_form = f"""<form method="post" action="/logins/unlock" class="add">{ask}
<input type="hidden" name="n" value="{int(n)}">
<input type="hidden" name="nonce" value="{_e(nonce)}">
<p>{tx("settings.logins.confirm", n=int(n), target=target, group=what)}</p>
<button class="btn">{tx("settings.logins.unlock")}</button>
<a class="btn" href="/logins?{_e(urlencode({"q": target, "group": group}))}">{
            tx("settings.logins.cancel")
        }</a></form>"""
    else:  # a GET: choosing a number spends nothing; the confirm form above does
        unlock_form = f"""<form method="get" action="/logins" class="add">{query}
<div><label class="field" for="n">{tx("settings.logins.how_many")}</label>
<input id="n" type="number" name="n" min="1" max="{most}" value="{min(most, 25) or 1}"
required></div>
<button class="btn">{tx("settings.logins.choose")}</button></form>"""
    found_line = tx("settings.logins.found", total=found.get("total", 0),
                    unlocked=found.get("total_unlocked", 0), locked=locked)  # fmt: skip
    cost = tx("settings.logins.cost", most=most, points=points, spent=spent, cap=cap)
    out += f"""<section class="card"><p>{found_line}</p><p>{cost}</p>{unlock_form}
<form method="post" action="/logins/save">{ask}
<button class="btn">{tx("settings.logins.save")}</button></form>{
        _logins_pages(target, group, page_no, int(found.get("total") or 0), tx)
    }</section>"""
    return out, found["items"]


def _logins_pages(target: str, group: str, page_no: int, total: int, tx) -> str:
    """Previous and next links, so every login can be reached, not only the first page (#187)."""
    pages = max(1, -(-total // LOGIN_PAGE))
    if pages == 1:
        return ""

    def link(n: int, key: str) -> str:
        q = _e(urlencode({"q": target, "group": group, "page": n}))
        return f'<a class="btn" href="/logins?{q}">{tx(key)}</a>'

    prev = link(page_no - 1, "settings.logins.prev") if page_no > 1 else ""
    after = link(page_no + 1, "settings.logins.next") if page_no < pages else ""
    return f"<p>{prev} {tx('report.page', page=page_no, pages=pages)} {after}</p>"


def logins_page(s: dict, lang: str, cfg: dict, key: str, form: dict,
                record=lambda target, result, detail: None) -> str:  # fmt: skip
    """Leaked logins (#178): free search, the cost before any unlock, unlock on confirm within the
    daily cap, save to OpenCTI with the unlocked passwords (D13, #203). `record` is told what
    is about to be shown, before it is shown (#193)."""

    def tx(k: str, **kw) -> str:
        return _e(t(k, lang, **kw))

    hidden = f'<input type="hidden" name="csrf" value="{_e(s["csrf"])}">'
    target = (form.get("q") or [""])[0].strip().lower()
    group = (form.get("group") or ["employees"])[0]
    page_no = (form.get("page") or ["1"])[0]
    page_no = int(page_no) if page_no.isascii() and page_no.isdigit() and int(page_no) > 0 else 1
    state = cfg.get("state")
    cap = unlock.read_cap(state) if state else 0
    spent = unlock.spent_today(state, datetime.now(UTC)) if state else 0
    groups = "".join(f'<option value="{g}"{" selected" if g == group else ""}>'
                     f"{tx(GROUP_LABELS[g])}</option>" for g in unlock.GROUPS)  # fmt: skip
    body = f"""<section class="card"><form method="get" action="/logins" class="add">
<div class="wide"><label class="field" for="q">{tx("settings.logins.target")}</label>
<input id="q" type="text" name="q" value="{_e(target)}" maxlength="254" required></div>
<div><label class="field" for="group">{tx("settings.logins.group")}</label>
<select id="group" name="group">{groups}</select></div>
<button class="btn">{tx("settings.search.submit")}</button></form></section>"""
    bought = s.get("unlocked_logins")  # bought logins: shown once, and only for their own target
    shown = bought["items"] if bought and bought["key"] == (target, group) else None
    if target:
        rows, result = [], "ok"
        try:
            part, rows = _logins_search(target, group, key, cap, spent, hidden, tx, page_no,
                                        (form.get("n") or [""])[0], s)  # fmt: skip
            rows = shown if shown is not None else rows
            body += part + _logins_table(rows, tx)
        except (rules.FormError, leakradar.LeakRadarError) as e:
            error = (tx(str(e)) if isinstance(e, rules.FormError)
                     else tx("settings.setup.leakradar_error", error=e))  # fmt: skip
            body += f'<section class="card"><p class="err">{error}</p></section>'
            rows, result = shown or [], "failed"
            body += _logins_table(rows, tx) if rows else ""  # paid for: never lost to an error
        passwords = sum(bool(x.get("unlocked") and x.get("password")) for x in rows)
        record(f"{target} {group} page {page_no}", result, f"{passwords} passwords shown")
        with _BOUGHT:  # only what was shown: not a newer unlock, not twice
            if shown is not None and s.get("unlocked_logins") is bought:
                del s["unlocked_logins"]
    # #287: today's spending as headline; search and logins wide, the spending card beside them
    cls = "unknown" if cap == 0 else "run" if spent >= cap else "good"  # off, cap hit, room
    line = tx("settings.logins.today", spent=spent, cap=cap)
    if state:
        spending = _spending_card(state, cap, spent, hidden, tx)
        body = f'<div class="split"><div class="col">{body}</div>'
        body += f'<div class="col">{spending}</div></div>'
    hint = f'<p class="hint">{tx("settings.logins.help")}</p>'
    body = f"""<main class="wide">{_flash(s)}<div class="list-head top-head">
<h1>{tx("settings.logins.title")}</h1></div>
<div class="page-head"><div><p class="headline {cls}">{line}</p>{hint}</div></div>{body}</main>"""
    return page(lang, t("settings.logins.title", lang), body, s, "/logins")


GROUP_LABELS = {"employees": "settings.logins.group.employees",
                "customers": "settings.logins.group.customers",
                "third_parties": "settings.logins.group.third_parties"}  # fmt: skip


def _spending_card(state: str, cap: int, spent: int, hidden: str, tx) -> str:
    """The daily points cap (0: spending off) and the ledger of unlocks (#178)."""
    last = ""
    for r in reversed(unlock.ledger(state)[-20:]):
        if "points" in r:
            what = tx("settings.logins.ledger_row", unlocked=r.get("unlocked", 0),
                      points=r["points"])  # fmt: skip
        else:  # no settlement: the whole reservation counts, as in spent_today
            what = tx("settings.logins.ledger_open", points=r.get("reserved", 0))
        last += (f"<li>{_e(r.get('at'))} · {_e(r.get('user'))} · {_e(r.get('target'))} "
                 f"{_e(r.get('group'))} · {what}</li>")  # fmt: skip
    last = last or f"<li>{tx('settings.logins.ledger_none')}</li>"
    try:
        unlock.ledger(state, strict=True)
        repair = ""
    except rules.FormError:
        repair = f"""<p class="err">{tx("settings.logins.error.ledger")}</p>
<form method="post" action="/logins/repair">{hidden}
<button class="btn">{tx("settings.logins.repair")}</button></form>"""
    return f"""<section class="card"><h2>{tx("settings.logins.spending")}</h2>
<p class="hint">{tx("settings.logins.spending_help")}</p>
<p>{tx("settings.logins.today", spent=spent, cap=cap)}</p>
<form method="post" action="/logins/cap" class="add">{hidden}
<div><label class="field" for="cap">{tx("settings.logins.cap")}</label>
<input id="cap" type="number" name="cap" min="0" max="{unlock.MAX_CAP}" value="{cap}"
required></div>
<button class="btn">{tx("settings.save")}</button></form>
<h2>{tx("settings.logins.ledger")}</h2><ul>{last}</ul>{repair}</section>"""


def _logins_table(rows: list[dict], tx) -> str:
    """Logins as LeakRadar lists them: the full name and password only once unlocked."""
    items = ""
    for r in rows:
        user = r.get("username") if r.get("unlocked") else r.get("username_masked")
        site = lr_stix.bare_url(r["url"]) if r.get("url") else ""
        word = _e(r.get("password") or "") if r.get("unlocked") else tx("settings.logins.locked")
        items += (f"<tr><td>{_e(user or '')}</td><td>{_e(site)}</td>"
                  f"<td>{_e(r.get('added_at') or '')}</td><td>{word}</td></tr>")  # fmt: skip
    head = "".join(f"<th>{tx(k)}</th>" for k in (
        "settings.logins.col.user", "settings.logins.col.site", "settings.logins.col.added",
        "settings.logins.col.password"))  # fmt: skip
    return f'<section class="card"><table><tr>{head}</tr>{items}</table></section>'


def save_logins(api, key: str, target: str, group: str) -> int:
    """Store a target's logins in OpenCTI as the signed-in admin; an unlocked login's password is
    in the Report (D13, #203)."""
    leaks, page_no = [], 1
    while len(leaks) < LOGIN_SAVE:
        found = unlock.logins(key, target, group, page_no, 100)
        leaks += found["items"]
        if len(found["items"]) < 100:
            break
        page_no += 1
    if not leaks:
        raise rules.FormError("settings.search.nothing_to_save")
    kind = unlock.target_kind(target)
    objs = lr_stix.logins_report(target.strip().lower(), group if kind == "domain" else "",
                                 leaks[:LOGIN_SAVE])  # fmt: skip
    if stix_import.import_bundle(api, lr_stix.bundle(objs)):  # logged with the ids (#189)
        raise rules.FormError("settings.error.not_taken")
    return min(len(leaks), LOGIN_SAVE)


def _version(v) -> tuple | None:
    return (
        tuple(int(x) for x in v.split(".")) if isinstance(v, str) and VERSION.fullmatch(v) else None
    )


RELEASE = re.compile(r"[0-9a-f]{40}")  # main's commit, as deploy/upgrade.sh (#294)
VERSION = re.compile(r"[0-9]{1,4}\.[0-9]{1,8}\.[0-9]{1,8}")


def read_status(job_dir: str, name: str = "status.json", kind: type = dict):
    """What a server job last wrote in its state/ folder: the upgrade job (deploy/upgrade.sh,
    #170) or the backup job (deploy/backup-job.sh, #282). Missing or of another shape: empty."""
    try:
        with open(os.path.join(job_dir, "state", name), encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        return kind()
    return found if isinstance(found, kind) else kind()


def write_request(job_dir: str, line: str, missing: str = "settings.upgrade.no_folder") -> None:
    """Ask a server job: deploy/upgrade.sh ("check" or "upgrade <commit>") or
    deploy/backup-job.sh ("now" or "schedule ..."). `missing`: the message when it cannot."""
    folder = os.path.join(job_dir, "request")
    try:
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".request-")
    except OSError:  # the folder is missing or not ours: docs/setup.md creates it
        raise rules.FormError(missing) from None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(line + "\n")
        os.replace(tmp, os.path.join(folder, "request"))
    except OSError:
        os.unlink(tmp)
        raise rules.FormError(missing) from None


def update_ready(st: dict) -> bool:
    """The server offers main's newest commit (#294), not installed; it checks again itself."""
    name = st.get("release")
    return (st.get("ready") is True and isinstance(name, str) and bool(RELEASE.fullmatch(name))
            and st.get("state") != "running")  # fmt: skip


def _age(stamp) -> float:
    """Seconds since an ISO time the server's job wrote; 0 when there is none to trust."""
    try:
        return time.time() - datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return 0.0


def upgrade_card(upgrade_dir: str, hidden: str, tx) -> tuple[str, str]:
    """Check for updates and one-click update (#172). The page only writes a request; the
    server's job does the upgrade, so this shows what it reports: the state as the page's
    headline with its actions, and a card of the versions (#287)."""
    st = read_status(upgrade_dir)
    short = st["release"][:12] if isinstance(st.get("release"), str) else ""  # a commit, shortened
    rows = "".join(
        f"<dt>{tx('settings.upgrade.' + k)}</dt><dd>{_e(short if k == 'release' else st[k])}</dd>"
        for k in ("running", "release", "tested", "newest", "checked") if st.get(k)
    )  # fmt: skip
    state, step, result = st.get("state"), st.get("step", ""), st.get("result", "")
    newest, tested = _version(st.get("newest")) or (), _version(st.get("tested"))
    hints, action = [], ""
    if not st.get("running"):
        cls, line = "unknown", tx("settings.upgrade.unchecked")
    elif update_ready(st):
        cls = "new"
        line = tx("settings.upgrade.ready", release=short, version=st.get("tested") or "?")
        action = f"""<form method="post" action="/upgrade/run">{hidden}
<button class="btn">{tx("settings.upgrade.update_now", release=short)}</button></form>"""
    else:
        cls = "good" if st.get("release") else "unknown"
        known = st.get("release")
        line = tx("settings.upgrade.up_to_date" if known else "settings.upgrade.no_release")
        if tested and newest > max(tested, _version(st["running"]) or ()):  # flagged (#294)
            cls, line = "run", tx("settings.upgrade.behind", version=st["newest"])
            hints.append(tx("settings.upgrade.untested"))
    if state == "running" and _age(st.get("updated")) > STUCK:  # killed: nobody wrote since (#229)
        cls, line = "bad", tx("settings.upgrade.state.stale", step=step, when=st["updated"])
        hints, action, state = [tx("settings.upgrade.state.stale_help")], "", "stale"
    elif state == "running":  # nothing to start while it runs
        cls, line, hints, action = "run", tx("settings.upgrade.state.running", step=step), [], ""
    elif state == "failed":
        hints.insert(0, line)
        cls, line = "bad", tx("settings.upgrade.state.failed", step=step, result=result)
    elif state == "done":
        hints.append(tx("settings.upgrade.state.done", step=step, result=result))
    if state != "running":
        action += f"""<form method="post" action="/upgrade/check">{hidden}
<button class="{"btn-ghost" if action else "btn"}">{tx("settings.upgrade.check")}</button></form>"""
    notes = "".join(f'<p class="hint">{h}</p>' for h in hints)
    head = f"""<div class="page-head"><div><p class="headline {cls}">{line}</p>{notes}</div>
<div class="row">{action}</div></div>"""
    versions = f"""<section class="card"><h2>{tx("settings.upgrade.title")}</h2>
<dl class="facts">{rows}</dl><p class="hint">{tx("settings.upgrade.help")}</p></section>"""
    return head, versions


def upgrade_page(app: App, s: dict, lang: str) -> str:
    cfg, hidden = app.setup, f'<input type="hidden" name="csrf" value="{_e(s["csrf"])}">'

    def tx(key: str, **kw) -> str:
        return _e(t(key, lang, **kw))

    head, versions = upgrade_card(cfg["upgrade"], hidden, tx) if cfg.get("upgrade") else ("", "")
    body = f"""<main class="wide">{_flash(s)}<div class="list-head top-head">
<h1>{tx("settings.tab.upgrade")}</h1></div>{head}
<div class="pair">{versions}{inventory_card(cfg.get("state"), s, hidden, tx)}</div></main>"""
    return page(lang, t("settings.title", lang), body, s, "/upgrade")


HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")  # as deploy/backup-job.sh
BACKUP_NAME = re.compile(r"(20[0-9]{2})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})[0-9]{2}Z")
DAYS = "1234567"  # 1 = Monday, as date +%u
STUCK = 6 * 3600  # "running" longer than this: the backup was cut off and never reported
DEFAULT_SCHEDULE = {"on": True, "time": "03:30", "days": DAYS, "keep": 7}  # until one is saved


def schedule_line(form: dict) -> str:
    """The Backups form as the backup job's request; the job checks it again."""

    def one(key: str) -> str:
        return (form.get(key) or [""])[0].strip()

    when, keep = one("time"), one("keep")
    if not HHMM.fullmatch(when):
        raise rules.FormError("settings.backups.bad_time")
    days = sorted({d for d in form.get("day", []) if len(d) == 1 and d in DAYS})
    if not days:
        raise rules.FormError("settings.backups.no_days")
    if not re.fullmatch(r"[1-9][0-9]?", keep):
        raise rules.FormError("settings.backups.bad_keep")
    return f"schedule {'on' if one('on') == '1' else 'off'} {when} {''.join(days)} {keep}"


def backups_card(backup_dir: str, hidden: str, tx) -> str:
    """When the server backs up and how many stay, Back up now, and the backups kept (#282).
    The page only writes a request; the server's job does the work and reports."""
    st = read_status(backup_dir)
    saved = read_status(backup_dir, "schedule.json")
    sch = {**DEFAULT_SCHEDULE, **saved}
    if not (HHMM.fullmatch(str(sch["time"])) and isinstance(sch["keep"], int)
            and isinstance(sch["days"], str) and set(sch["days"]) <= set(DAYS)):  # fmt: skip
        sch = DEFAULT_SCHEDULE
    zone = f" ({_e(saved['zone'])})" if isinstance(saved.get("zone"), str) else ""

    state, at = st.get("state"), st.get("at") if isinstance(st.get("at"), int) else None
    if state == "running" and (not at or time.time() - at > STUCK):  # cut off: a reboot
        state = "failed"
    # #287: the state is the page's headline, Back up now its action at the top right
    action = ""
    if state == "running":
        cls, now = "run", tx("settings.backups.running")
    else:
        key = {"done": "settings.backups.done", "failed": "settings.backups.failed"}.get(state)
        cls = ("bad" if state == "failed" else "good") if key and at else "unknown"
        now = tx(key, time=_when(at)) if key and at else tx("settings.backups.never")
        action = f"""<form method="post" action="/backups/now">{hidden}
<button class="btn">{tx("settings.backups.now")}</button></form>"""
    names = [tx(f"settings.backups.day.{d}") for d in DAYS]
    if not sch["on"]:
        summary = tx("settings.backups.summary.off")
    else:
        days = (tx("settings.backups.every_day") if sch["days"] == DAYS
                else ", ".join(names[int(d) - 1] for d in sch["days"]))  # fmt: skip
        summary = tx("settings.backups.summary", days=days, time=sch["time"], keep=sch["keep"])
        if sch["days"] != DAYS:  # Health calls a backup older than a day a problem (#250)
            summary += f'</p><p class="hint">{tx("settings.backups.not_daily")}'
    chips = "".join(
        f'<label class="chip"><input type="checkbox" name="day" value="{d}"'
        f'{" checked" if d in sch["days"] else ""}><span>{names[int(d) - 1]}</span></label>'
        for d in DAYS
    )  # fmt: skip
    on = " checked" if sch["on"] else ""
    form = f"""<form method="post" action="/backups/schedule" class="stack">{hidden}
<div class="chips"><label class="chip"><input type="checkbox" name="on" value="1"{on}>
<span>{tx("settings.backups.on")}</span></label></div>
<div class="row"><div>
<label class="field" for="backup-time">{tx("settings.backups.time")}{zone}</label>
<input id="backup-time" type="time" name="time" value="{_e(sch["time"])}" required></div>
<div><label class="field" for="backup-keep">{tx("settings.backups.keep")}</label>
<input id="backup-keep" type="number" name="keep" min="1" max="99" value="{_e(sch["keep"])}"
required></div></div>
<fieldset><legend class="field">{tx("settings.backups.days")}</legend>
<div class="chips">{chips}</div></fieldset>
<button class="btn">{tx("settings.backups.save")}</button></form>"""

    def listed_ok(b) -> bool:  # written by root, but never trusted for a path or markup
        return (isinstance(b, dict) and isinstance(b.get("bytes"), int)
                and bool(BACKUP_NAME.fullmatch(str(b.get("name")))))  # fmt: skip

    kept = [b for b in read_status(backup_dir, "list.json", list) if listed_ok(b)]
    if kept:
        top = max(b["bytes"] for b in kept) or 1
        rows = ""
        for b in kept:
            y, mo, d, h, mi = BACKUP_NAME.fullmatch(b["name"]).groups()
            wide = min(max(100 * b["bytes"] / top, 0.5), 100)
            shown = _iso(dashboard.size(b["bytes"]))
            rows += (f'<div class="bar-row"><span class="bar-name">'
                     f"{_e(_iso(f'{y}-{mo}-{d} {h}:{mi} UTC'))}</span>"
                     f'<span class="bar"><i style="width:{wide:.1f}%"></i></span>'
                     f'<span class="bar-value">{_e(shown)}</span></div>')  # fmt: skip
        total = dashboard.size(sum(b["bytes"] for b in kept))
        listed = f'<p class="hint">{tx("settings.backups.kept", n=len(kept), size=total)}</p>{rows}'
    else:
        listed = f'<p class="hint">{tx("settings.backups.none")}</p>'
    return f"""<div class="page-head"><div><p class="headline {cls}">{now}</p>
<p class="hint">{tx("settings.backups.help")}</p></div>{action}</div>
<div class="pair"><section class="card"><h2>{tx("settings.backups.when")}</h2>
<p class="lead">{summary}</p>{form}</section>
<section class="card bars"><h2>{tx("settings.backups.list")}</h2>{listed}</section></div>"""


def backups_page(app: App, s: dict, lang: str) -> str:
    hidden = f'<input type="hidden" name="csrf" value="{_e(s["csrf"])}">'

    def tx(key: str, **kw) -> str:
        return _e(t(key, lang, **kw))

    body = f"""<main class="wide">{_flash(s)}<div class="list-head top-head">
<h1>{tx("settings.tab.backups")}</h1></div>{backups_card(app.setup["backup"], hidden, tx)}</main>"""
    return page(lang, t("settings.title", lang), body, s, "/backups")


def setup_page(app: App, s: dict, lang: str) -> str:
    cfg, csrf = app.setup, _e(s["csrf"])
    msg = _flash(s)
    hidden = f'<input type="hidden" name="csrf" value="{csrf}">'

    def tx(key: str, **kw) -> str:
        return _e(t(key, lang, **kw))

    try:
        current, problem = setup.configured(cfg["channels"]), ""
    except ChannelError as e:  # a hand edit alerting would refuse too: say so, edit nothing
        current, problem = {}, f'<p class="err">{tx("settings.setup.error.file", error=e)}</p>'
    rows = "".join(f"""<form method="post" action="/setup/channel" class="chan">{hidden}
<input type="hidden" name="name" value="{_e(n)}"><span class="term-value">{_e(n)}</span>
<input type="text" name="destinations" dir="ltr" value="{_e(d)}"
aria-label="{tx("settings.setup.col.dest")}">
<button class="btn" name="op" value="save">{tx("settings.save")}</button>
<button class="btn-danger" name="op" value="delete">{tx("settings.setup.delete")}</button>
</form>""" for n, d in sorted(current.items()))  # fmt: skip
    rows = rows or f'<p class="hint">{tx("settings.setup.none")}</p>'
    bot = ("good", "settings.setup.bot_set") if setup.bot_is_set(cfg["bot"]) else (
        "bad", "settings.setup.bot_unset")  # fmt: skip
    restarts = "".join(f"""<form method="post" action="/setup/restart">{hidden}
<input type="hidden" name="service" value="{_e(name)}">
<button class="btn-ghost">{tx("settings.setup.restart_one", name=name)}</button></form>"""
                       for name in sorted(cfg["containers"]))  # fmt: skip
    # #287: alert channels wide, with the bot and the test beside them; then LeakRadar, restarts
    body = f"""<main class="wide">{msg}<div class="list-head top-head">
<h1>{tx("settings.setup.title")}</h1></div><p class="lead">{tx("settings.setup.help")}</p>
<div class="split"><section class="card"><h2>{tx("settings.setup.channels")}</h2>
<p class="hint">{tx("settings.setup.channels_help")}</p>{problem}<div class="stack">{rows}</div>
<form method="post" action="/setup/channel" class="add">{hidden}
<div><label class="field" for="new-name">{tx("settings.setup.col.name")}</label>
<input id="new-name" type="text" name="name" dir="ltr" maxlength="32" required></div>
<div><label class="field" for="new-dest">{tx("settings.setup.col.dest")}</label>
<input id="new-dest" type="text" name="destinations" dir="ltr" required
placeholder="telegram:-1001234567890, log:owner"></div>
<button class="btn" name="op" value="save">{tx("settings.setup.add")}</button></form></section>
<div class="col"><section class="card"><h2>{tx("settings.setup.bot")}</h2>
<p class="hint">{tx("settings.setup.bot_help")}</p>
<p><span class="status-pill {bot[0]}">{tx(bot[1])}</span></p>
<form method="post" action="/setup/bot" class="add">{hidden}
<div class="wide"><label class="field" for="bot">{tx("settings.setup.bot_new")}</label>
<input id="bot" type="password" name="bot" autocomplete="off" required></div>
<button class="btn">{tx("settings.setup.bot_replace")}</button></form></section>
<section class="card"><h2>{tx("settings.setup.test")}</h2>
<p class="hint">{tx("settings.setup.test_help")}</p>
<form method="post" action="/setup/test">{hidden}
<button class="btn">{tx("settings.setup.test_send")}</button></form></section></div></div>
{leakradar_card(cfg.get("leakradar"), hidden, tx)}
<section class="card"><h2>{tx("settings.setup.restart")}</h2>
<p class="hint">{tx("settings.setup.restart_help")}</p><div class="row">{restarts}</div></section>
</main>"""
    return page(lang, t("settings.title", lang), body, s, "/setup")


AUDIT_FIELDS = {  # action -> the form fields that name its target; never a secret (#193)
    "/setup/channel": ("op", "name"),
    "/setup/leakradar/monitor": ("id", "on"),
    "/setup/leakradar/watch": ("term",),
    "/setup/restart": ("service",),
    "/backups/schedule": ("on", "time", "keep"),
    "/logins/cap": ("cap",),
    "/logins/unlock": ("q", "group", "n"),
    "/logins/save": ("q", "group"),
}


def handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "hex703-settings"
        timeout = TIMEOUT

        def log_message(self, fmt, *args):  # no query strings or bodies in the log
            status = args[1] if len(args) > 1 else ""  # %r: a request cannot forge a log line
            log.info("%r %r %s", self.command, urlparse(getattr(self, "path", "")).path, status)

        def _guard(self, answer) -> None:
            """What cannot be recorded is not done and not shown (#193)."""
            try:
                answer()
            except AuditError:
                lang = self._lang()
                text = f'<p class="err">{_e(t("settings.error.audit", lang))}</p>'
                self._send(503, page(lang, "503", text))

        def _note(self, user: dict, action: str, result: str, target: str = "", detail: str = "",
                  rid: str = "") -> None:  # fmt: skip
            """A line after the fact: the action is done, so a failed write is only logged."""
            try:
                app.audit.write(user, action, result, target, detail, rid)
            except AuditError:
                pass  # logged by Audit

        @contextmanager
        def _recorded(self, s: dict, action: str, target: str):
            """A "started" line before the action (or it does not happen), its result after.
            Yields a dict; what is put in ["detail"] goes into the result line."""
            rid, note = app.audit.write(s, action, "started", target), {"detail": ""}
            try:
                yield note
            except rules.FormError as e:  # str(e) is a text key
                result = "partial" if str(e) == "settings.error.not_taken" else "refused"
                self._note(s, action, result, target, f"{e} {note['detail']}".strip(), rid)
                raise
            except Exception as e:  # never the message: it could hold a path, URL or value
                detail = f"{type(e).__name__} {note['detail']}".strip()
                self._note(s, action, "failed", target, detail, rid)
                raise
            self._note(s, action, "ok", target, note["detail"], rid)

        def _may(self, s: dict, action: str, target: str = "") -> bool:
            """The role `action` needs (ACTION_ROLE, else admin), asked of OpenCTI each time; a
            refusal is in the audit log."""
            role = ACTION_ROLE.get(action, "admin")
            if role in self._roles_now(s):
                return True
            why = ("not confirmed as an OpenCTI admin" if role == "admin"
                   else f"not in OpenCTI group {opencti.GROUPS[role]!r} nor admin")  # fmt: skip
            self._note(s, action, "refused", target, why)
            return False

        def _cookie(self, name: str) -> str | None:
            jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
            return jar[name].value if name in jar else None

        def _lang(self) -> str:
            asked = parse_qs(urlparse(self.path).query).get("lang", [None])[0]
            lang = asked or self._cookie("hex703_lang") or app.lang
            return lang if lang in LANGS else "en"

        def _send(self, status: int, body: str = "", headers: dict | None = None) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            for k, v in {**HEADERS, **(headers or {})}.items():
                self.send_header(k, v)
            if body:
                self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _redirect(self, extra: dict | None = None, to: str = "/") -> None:
            self._send(303, headers={"Location": to, **(extra or {})})

        def _form(self) -> dict[str, list[str]] | None:
            raw = self.headers.get("Content-Length") or "0"
            if not raw.isdigit() or int(raw) > MAX_BODY:  # no negative, no text, no huge body
                return None
            return parse_qs(self.rfile.read(int(raw)).decode("utf-8", "replace"))

        def _secure(self) -> str:
            """Marks a cookie Secure when the browser came over HTTPS (#253): the proxy (#20) says
            so. Without the proxy the page is plain HTTP on localhost, where Secure would lose the
            cookie. A client that sends the header itself only changes its own cookie."""
            return "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""

        def _host_ok(self) -> bool:
            """Only requests addressed to this page (DNS rebinding: another name pointing here)."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in app.hosts

        def _login(self, lang: str, status: int = 200, error: str = "") -> None:
            token = secrets.token_urlsafe(32)  # the sign-in form's CSRF token, also as a cookie
            cookie = f"{LOGIN_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict{self._secure()}"
            self._send(status, login_page(lang, token, error), {"Set-Cookie": cookie})

        def do_GET(self):
            self._guard(self._get)

        def do_POST(self):
            self._guard(self._post)

        def _get(self):
            lang = self._lang()
            if not self._host_ok():
                return self._send(421, page(lang, "421", "<p>421</p>"))
            set_lang = {
                "Set-Cookie": f"hex703_lang={lang}; Path=/; SameSite=Strict{self._secure()}"
            }
            path = urlparse(self.path).path
            if path not in (
                "/",
                "/health",
                "/watchlist",
                "/setup",
                "/search",
                "/logins",
                "/upgrade",
                "/backups",
                "/leakradar/post",
            ):
                return self._send(404, page(lang, "404", "<p>404</p>"))
            s = app.session(self._cookie(COOKIE))
            if not s:
                return self._login(lang)
            if path == "/":  # Health is what a person sees first
                return self._redirect(set_lang, "/health")
            if path == "/setup":
                if not (app.setup and self._may(s, "setup.view")):  # not shown, not there
                    return self._send(404, page(lang, "404", "<p>404</p>"))
                return self._send(200, setup_page(app, s, lang), set_lang)
            if path == "/leakradar/post":
                return self._reveal(s, lang)
            if path == "/search":
                return self._search(s, lang)
            if path == "/logins":
                key_file = (app.setup or {}).get("leakradar")
                form = parse_qs(urlparse(self.path).query)
                if not (key_file and self._may(s, "logins.view", (form.get("q") or [""])[0])):
                    return self._send(404, page(lang, "404", "<p>404</p>"))

                rid = ""
                if (form.get("q") or [""])[0].strip():
                    rid = app.audit.write(s, "logins.view", "started", form["q"][0].strip())

                def record(target: str, result: str, detail: str) -> None:
                    app.audit.write(s, "logins.view", result, target, detail, rid)

                key = leakradar.read_key(key_file)
                body = logins_page(s, lang, app.setup, key, form, record)
                return self._send(200, body, set_lang)
            if path == "/backups":
                if not ((app.setup or {}).get("backup") and self._may(s, "backups.view")):
                    return self._send(404, page(lang, "404", "<p>404</p>"))
                return self._send(200, backups_page(app, s, lang), set_lang)
            if path == "/upgrade":
                if not (app.setup and self._may(s, "upgrade.view")):
                    return self._send(404, page(lang, "404", "<p>404</p>"))
                return self._send(200, upgrade_page(app, s, lang), set_lang)
            if path == "/health":
                try:
                    still = parse_qs(urlparse(self.path).query).get("still") == ["1"]
                    body = health_page(s, lang, read_health(app.health_file), app.wall(), still)
                except Exception as e:  # a file of another shape: say "not reported", not 500
                    log.error("health file not readable: %s", type(e).__name__)
                    body = health_page(s, lang, None, app.wall())
                return self._send(200, body, set_lang)
            try:
                terms = opencti.terms(s["api"])
            except Exception as e:
                s["flash"] = ("err", str(e))
                terms = []
            self._send(200, terms_page(app, s, lang, terms), set_lang)

        def _post(self):
            lang, path = self._lang(), urlparse(self.path).path
            if not self._host_ok():
                return self._send(421, page(lang, "421", "<p>421</p>"))
            form = self._form()
            if form is None:
                return self._send(413, page(lang, "413", "<p>413</p>"))
            if path == "/login":
                expected = self._cookie(LOGIN_COOKIE) or ""
                given = (form.get("csrf") or [""])[0]
                if not expected or not same(given, expected):
                    return self._login(lang, 403)  # a sign-in posted from another site
                try:
                    field = {k: (form.get(k) or [""])[0] for k in ("token", "email", "password")}
                    sid, user = app.sign_in(
                        field["token"].strip(), field["email"].strip(), field["password"]
                    )  # a password keeps its spaces
                except Exception as e:
                    asked = field["email"].strip() or "API token"
                    self._note({}, "sign-in", "refused", asked, type(e).__name__)
                    if getattr(e, "unreachable", False):  # say so: not the credentials (F41)
                        return self._login(lang, 503, t("settings.login.unreachable", lang))
                    return self._login(lang, 401, t("settings.login.failed", lang))
                how = "password" if field["email"].strip() else "API token"
                self._note(user, "sign-in", "ok", detail=how)
                flags = f"; Path=/; HttpOnly; SameSite=Strict{self._secure()}"
                return self._redirect({"Set-Cookie": f"{COOKIE}={sid}{flags}"}, "/health")
            sid = self._cookie(COOKIE)
            s = app.session(sid)
            if not s:
                return self._redirect()
            if not same((form.get("csrf") or [""])[0], s["csrf"]):
                return self._send(403, page(lang, "403", "<p>403</p>"))
            if path == "/logout":
                app.end(sid)
                self._note(s, "sign-out", "ok")
                return self._redirect(
                    {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0{self._secure()}"}
                )
            if path.startswith(("/setup/", "/upgrade/", "/logins/", "/backups/")):
                return self._setup(path, form, s, lang)
            if path == "/search/save":
                return self._save_search(form, s, lang)
            target = " ".join((form.get(k) or [""])[0] for k in ("kind", "value", "id")).strip()
            try:
                with self._recorded(s, "watchlist " + path, target) as note:
                    s["flash"] = ("msg", self._act(path, form, s, lang, note))
            except AuditError:
                raise
            except rules.FormError as e:
                s["flash"] = ("err", t(str(e), lang))
            except opencti.OpenCTIError as e:
                s["flash"] = ("err", t("settings.error.opencti", lang, error=e))
            except Exception as e:  # never drop the connection: the user sees an error instead
                log.error("%r failed: %s", path, type(e).__name__)
                s["flash"] = ("err", t("settings.error.opencti", lang, error=type(e).__name__))
            self._redirect(to="/watchlist")

        def _act(self, path: str, form: dict, s: dict, lang: str, note: dict) -> str:
            api = s["api"]
            if path == "/add":
                entity, value = rules.new_term(form)
                opencti.add_term(api, entity, value)
                return t("settings.done.added", lang, value=value)
            term_id = (form.get("id") or [""])[0]
            term = next((x for x in opencti.terms(api) if x["id"] == term_id), None)
            if not term:  # only terms that are on the watchlist can be edited here
                raise rules.FormError("settings.error.no_term")
            note["detail"] = term["value"]
            if path == "/term":
                want = rules.wanted(form, app.channels)
                add, remove = rules.changes(list(term["labels"]), want, app.channels)
                note["detail"] += f" +{sorted(add)} -{sorted(remove)}"
                opencti.relabel(api, term_id, add, {v: term["labels"][v] for v in remove})
                return t("settings.done.saved", lang, value=term["value"])
            if path == "/unwatch":
                opencti.unwatch(api, term_id, term["labels"])
                return t("settings.done.unwatched", lang, value=term["value"])
            raise rules.FormError("settings.error.unknown")

        def _reveal(self, s: dict, lang: str) -> None:
            """A dark web post in full (HEX703 Reveal, #195): logged with who opened which post."""
            key_file = (app.setup or {}).get("leakradar")
            post_id = parse_qs(urlparse(self.path).query).get("id", [""])[0]
            if not (key_file and self._may(s, "post.reveal", post_id)):  # not shown, not there
                return self._send(404, page(lang, "404", "<p>404</p>"))
            rid = app.audit.write(s, "post.reveal", "started", post_id)
            try:
                found = leakradar.post(leakradar.read_key(key_file), post_id)
            except rules.FormError:
                self._note(s, "post.reveal", "refused", post_id, "not a post id", rid)
                return self._send(404, page(lang, "404", "<p>404</p>"))
            except leakradar.LeakRadarError as e:
                self._note(s, "post.reveal", "failed", post_id, type(e).__name__, rid)
                error = t("settings.setup.leakradar_error", lang, error=e)
                return self._send(502, post_page(s, lang, None, error))
            app.audit.write(s, "post.reveal", "ok", post_id, rid=rid)  # before it is shown
            self._send(200, post_page(s, lang, found))

        def _search(self, s: dict, lang: str) -> None:
            """The Search tab (HEX703 Search, #195). A search spends no points."""
            key_file = (app.setup or {}).get("leakradar")
            form = parse_qs(urlparse(self.path).query)
            asked = (form.get("q") or [""])[0]
            if not (key_file and self._may(s, "search", asked)):  # not shown, not there
                return self._send(404, page(lang, "404", "<p>404</p>"))
            key, result = leakradar.read_key(key_file), "ok"
            rid = app.audit.write(s, "search", "started", asked) if asked else ""
            search, found, error, sources, points = None, None, "", [], None
            try:  # the filters and the cost line are extras: the search works without them
                sources, points = leakradar.dark_web_sources(key), leakradar.points(key)
            except leakradar.LeakRadarError:
                pass
            try:
                if form.get("q"):
                    search = leakradar.search_from(form)
                    found = leakradar.dark_web_search(key, search)
            except rules.FormError as e:
                error, result = t(str(e), lang), "refused"
            except leakradar.LeakRadarError as e:
                error, result = t("settings.setup.leakradar_error", lang, error=e), "failed"
            if asked:
                total = found.get("total", 0) if found else 0
                app.audit.write(s, "search", result, asked, f"{total} posts found", rid)
            self._send(200, search_page(s, lang, search, found, error, sources, points))

        def _save_search(self, form: dict, s: dict, lang: str) -> None:
            """Save in the background (up to 1,000 posts can take minutes); the tab shows it."""
            key_file = (app.setup or {}).get("leakradar")
            asked = (form.get("q") or [""])[0]
            if not (key_file and self._may(s, "search.save", asked)):
                return self._send(403, page(lang, "403", "<p>403</p>"))
            try:
                search = leakradar.search_from(form)
            except rules.FormError as e:
                self._note(s, "search.save", "refused", asked, str(e))
                s["flash"] = ("err", t(str(e), lang))
                return self._redirect(to="/search")
            back = "/search?" + urlencode({"q": search.query})
            rid = app.audit.write(s, "search.save", "started", search.query, repr(search))
            key, api = leakradar.read_key(key_file), s["api"]
            try:  # the first page now: the tab shows the real total from the start (#183)
                plan = save_plan(key, search)
            except Exception as e:  # LeakRadar or anything else: its type, never its message
                failed = not isinstance(e, rules.FormError)
                why = type(e).__name__ if failed else str(e)
                s["flash"] = ("err", t("settings.setup.leakradar_error", lang, error=why) if failed
                              else t(why, lang))  # fmt: skip
                self._note(s, "search.save", "failed" if failed else "refused", search.query,
                           why, rid)  # fmt: skip
                return self._redirect(to=back)
            with app.lock:  # one save at a time per session, even on a double click
                busy = (s.get("save_job") or {}).get("state") == "running"
                if not busy:
                    job = s["save_job"] = {"q": search.query, "done": 0, "total": plan[1],
                                           "state": "running", "error": ""}  # fmt: skip
            if busy:
                s["flash"] = ("err", t("settings.search.job.busy", lang))
                self._note(s, "search.save", "refused", search.query, "busy", rid)
                return self._redirect(to=back)
            sid = self._cookie(COOKIE)

            def keep_going() -> bool:
                return app.session(sid) is s and "search" in self._roles_now(s)

            reveal = app.setup.get("reveal_url", "")

            def ended(result: str, why: str = "") -> None:
                lost = job.get("lost", 0)
                if lost or (job["done"] and result != "ok"):
                    result = "partial"  # some posts are in OpenCTI, not all
                detail = f"{job['done']} of {job['total']} posts, {lost} objects not taken {why}"
                self._note(s, "search.save", result, search.query, detail.strip(), rid)

            def work() -> None:
                try:
                    save_search(api, key, search, reveal, job, keep_going, plan)
                    job["state"] = "done"
                    ended("ok")
                except rules.FormError as e:
                    job.update(state="failed", error=t(str(e), lang))
                    ended("refused", str(e))
                except Exception as e:  # LeakRadar or OpenCTI: say which, never a body
                    job.update(state="failed", error=type(e).__name__)
                    ended("failed", type(e).__name__)

            threading.Thread(target=work, daemon=True).start()
            self._redirect(to=back)

        def _roles_now(self, s: dict) -> frozenset[str]:
            """Asked of OpenCTI each time: a right or group removed mid-session counts at once."""
            try:
                user = opencti.me(s["api"])
                s["admin"], s["roles"] = opencti.is_admin(user), opencti.roles(user)
            except opencti.OpenCTIError:
                s["admin"], s["roles"] = False, frozenset()
            return s["roles"]

        def _setup(self, path: str, form: dict, s: dict, lang: str) -> None:
            """A Setup, Upgrade or Leaked logins action, for its role (ACTION_ROLE; else admins),
            asked of OpenCTI again for each one (rights can
            change during a session). Each one is in the audit log with who did it."""
            target = " ".join((form.get(k) or [""])[0] for k in AUDIT_FIELDS.get(path, ())).strip()
            if not (app.setup and self._may(s, path, target)):
                return self._send(403, page(lang, "403", "<p>403</p>"))
            try:
                with self._recorded(s, path, target) as note:
                    done, note["detail"] = self._setup_act(path, form, lang, s)
                s["flash"] = ("msg", done)
            except AuditError:
                raise
            except rules.FormError as e:
                s["flash"] = ("err", t(str(e), lang))
            except ChannelError as e:
                s["flash"] = ("err", t("settings.setup.error.file", lang, error=e))
            except leakradar.LeakRadarError as e:  # method, path and HTTP status only
                log.error("%r failed: %s", path, e)
                s["flash"] = ("err", t("settings.setup.leakradar_error", lang, error=e))
            except Exception as e:  # never the message: it could hold a path or a URL
                log.error("%r failed: %s", path, type(e).__name__)
                s["flash"] = ("err", t("settings.setup.error.failed", lang, error=type(e).__name__))
            if path.startswith("/logins/"):
                q = {k: (form.get(k) or [""])[0] for k in ("q", "group") if form.get(k)}
                return self._redirect(to="/logins" + ("?" + urlencode(q) if q else ""))
            back = next((p for p in ("/upgrade", "/backups") if path.startswith(p + "/")), "/setup")
            self._redirect(to=back)

        def _setup_act(self, path: str, form: dict, lang: str, s: dict) -> tuple[str, str]:
            """-> (message for the page, detail for the audit log)."""
            cfg = app.setup

            def one(key: str) -> str:
                return (form.get(key) or [""])[0]

            if path == "/setup/channel":
                name = setup.channel_name(one("name"))
                if one("op") == "delete":
                    setup.save_channel(cfg["channels"], name, None)
                    return t(
                        "settings.setup.done.deleted", lang, name=name
                    ), f"channel {name} deleted"
                value = setup.destinations(one("destinations"))
                setup.save_channel(cfg["channels"], name, value)
                return t("settings.setup.done.saved", lang, name=name), f"channel {name} = {value}"
            if path == "/setup/bot":
                setup.replace_bot(cfg["bot"], one("bot"))
                return t("settings.setup.done.bot", lang), "alert bot token replaced"
            if path == "/setup/test":
                n, failed = setup.send_test(cfg["channels"], cfg["bot"], cfg["alert_lang"])
                why = "; ".join(f"{k}:{a} ({lg}): {w}" for k, a, lg, w in failed)  # #278
                done = t("settings.setup.done.test", lang, n=n, failed=len(failed))
                return (f"{done} {why}" if why else done,
                        f"test message to {n} destinations, {len(failed)} failed")  # fmt: skip
            if path == "/setup/leakradar/monitor" and cfg.get("leakradar"):
                on, name = one("on") == "1", one("name")
                leakradar.set_active(leakradar.read_key(cfg["leakradar"]), one("id"), on)
                if on:
                    return (t("settings.setup.done.leakradar_on", lang, name=name),
                            f"LeakRadar monitor {one('id')} switched on")  # fmt: skip
                return (t("settings.setup.done.leakradar_off", lang, name=name),
                        f"LeakRadar monitor {one('id')} switched off")  # fmt: skip
            if path == "/setup/leakradar/watch" and cfg.get("leakradar"):
                term = one("term").strip()
                leakradar.add_dark_web_watch(leakradar.read_key(cfg["leakradar"]), term)
                return (t("settings.setup.done.leakradar_watch", lang, term=term),
                        f"LeakRadar dark web watch added: {term}")  # fmt: skip
            if path == "/setup/leakradar/key" and cfg.get("leakradar"):
                leakradar.replace_key(cfg["leakradar"], one("key"))
                return t("settings.setup.done.leakradar_key", lang), "LeakRadar key replaced"
            if path == "/upgrade/snapshot/save" and cfg.get("state"):
                snap = inventory.take(s["api"])  # as the signed-in admin
                save_snapshot(cfg["state"], snap)
                return (t("settings.setup.done.inventory_saved", lang, version=snap["version"]),
                        f"upgrade check: snapshot saved (OpenCTI {snap['version']})")  # fmt: skip
            if path == "/upgrade/snapshot/compare" and cfg.get("state"):
                snap = read_snapshot(cfg["state"])
                if not snap:
                    raise rules.FormError("settings.setup.inventory_none")
                rows = inventory.compare(snap, inventory.take(s["api"]))
                s["inventory_rows"] = rows
                lost = sum(r["status"] in inventory.PROBLEMS for r in rows)
                return (t("settings.setup.done.inventory_compared", lang, n=lost),
                        f"upgrade check: compared, {lost} problem(s)")  # fmt: skip
            if path == "/logins/cap" and cfg.get("state"):
                cap = unlock.set_cap(cfg["state"], one("cap"))
                return t(
                    "settings.logins.done.cap", lang, cap=cap
                ), f"LeakRadar daily cap set to {cap}"
            if path == "/logins/unlock" and cfg.get("state") and cfg.get("leakradar"):
                n = one("n")
                if not n.isascii() or not n.isdigit():
                    raise rules.FormError("settings.logins.error.nothing")
                ok = s.pop("unlock_confirm", None)  # one spend per confirm page: no double submit
                asked = (one("q"), one("group"), int(n))
                if not (ok and same(one("nonce"), ok["nonce"])
                        and asked == (ok["q"], ok["group"], ok["n"])):  # fmt: skip
                    raise rules.FormError("settings.logins.error.confirm")
                key = leakradar.read_key(cfg["leakradar"])
                items, spent = unlock.unlock(key, ok["q"], ok["group"], ok["n"], cfg["state"],
                                             s["name"])  # fmt: skip
                with _BOUGHT:
                    s["unlocked_logins"] = {"key": (ok["q"], ok["group"]), "items": items}
                done = t("settings.logins.done.unlock", lang, n=len(items), points=spent)
                return (
                    done,
                    f"LeakRadar unlock: {ok['q']} {ok['group']}: {len(items)}, {spent} points",
                )
            if path == "/logins/repair" and cfg.get("state"):
                n = unlock.repair(cfg["state"], s["name"], datetime.now(UTC))
                return (t("settings.logins.done.repair", lang, n=n),
                        f"LeakRadar ledger repaired: {n} unreadable line(s) set aside")  # fmt: skip
            if path == "/logins/save" and cfg.get("leakradar"):
                key = leakradar.read_key(cfg["leakradar"])
                n = save_logins(s["api"], key, one("q"), one("group"))
                done = t("settings.logins.done.save", lang, n=n, q=one("q"))
                return done, f"leaked logins saved to OpenCTI: {one('q')} ({n})"
            if path == "/upgrade/check" and cfg.get("upgrade"):
                write_request(cfg["upgrade"], "check")
                return t("settings.upgrade.done.check", lang), "update check requested"
            if path == "/upgrade/run" and cfg.get("upgrade"):
                st = read_status(cfg["upgrade"])
                if not update_ready(st):
                    raise rules.FormError("settings.upgrade.not_ready")
                snap, note = read_snapshot(cfg["state"]) if cfg.get("state") else None, "kept"
                if cfg.get("state") and (not snap or snap["version"] != st["running"]):
                    save_snapshot(
                        cfg["state"], inventory.take(s["api"])
                    )  # none for this version yet
                    note = "saved"
                write_request(cfg["upgrade"], f"upgrade {st['release']}")
                done = t("settings.upgrade.done.run", lang, release=st["release"][:12])
                return done, f"update to {st['release']} requested (snapshot {note})"
            if path == "/backups/now" and cfg.get("backup"):
                st = read_status(cfg["backup"])
                at = st.get("at") if isinstance(st.get("at"), int) else 0
                if st.get("state") == "running" and time.time() - at <= STUCK:
                    raise rules.FormError("settings.backups.busy")
                write_request(cfg["backup"], "now", "settings.backups.no_folder")
                return t("settings.backups.done.now", lang), "backup requested"
            if path == "/backups/schedule" and cfg.get("backup"):
                line = schedule_line(form)
                write_request(cfg["backup"], line, "settings.backups.no_folder")
                return t("settings.backups.done.saved", lang), f"backup {line}"
            if path == "/setup/restart":
                service = one("service")
                if service not in cfg["containers"]:
                    raise rules.FormError("settings.error.unknown")
                setup.restart(cfg["restart_url"], cfg["containers"][service])
                return t("settings.setup.done.restart", lang, name=service), f"restarted {service}"
            raise rules.FormError("settings.error.unknown")

    return Handler


def serve(app: App, host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), handler(app))
