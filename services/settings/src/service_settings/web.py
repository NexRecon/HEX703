"""The HEX703 settings page (#34): watchlist terms and their alert rules, as OpenCTI labels.

Sign-in: the user pastes their own OpenCTI API token (OpenCTI > profile > API access); the page
checks it with OpenCTI and then acts as that user, with that user's rights. The token lives
only in this process's memory, tied to a random session cookie (HttpOnly, SameSite=Strict); it
is never written to disk or logs, and the session ends after SETTINGS_SESSION_MINUTES. Every
form carries the session's CSRF token. The page is published on 127.0.0.1 only (compose).
"""

import html
import logging
import secrets
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from hex_common.i18n import LANGS, t
from hex_common.watchlist import KINDS, SEVERITIES, WATCH_LABEL
from service_settings import opencti, rules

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
                 clock=time.monotonic, hosts=("127.0.0.1", "localhost")):  # fmt: skip
        self.make_api, self.channels, self.lang = make_api, sorted(channels), lang
        self.ttl, self.clock, self.hosts = session_minutes * 60, clock, set(hosts)
        self.sessions = {}  # sid -> {api, name, csrf, until, flash}
        self.lock = threading.Lock()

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

    def sign_in(self, token: str) -> tuple[str, dict]:
        api = self.make_api(token)
        user = opencti.me(api)  # raises when OpenCTI refuses the token
        sid = secrets.token_urlsafe(32)
        s = {
            "api": api,
            "name": user.get("name") or user.get("user_email"),
            "csrf": secrets.token_urlsafe(32),
            "until": self.clock() + self.ttl,
            "flash": None,
        }
        with self.lock:
            self.sessions[sid] = s
        return sid, s


def _e(value) -> str:
    return html.escape(str(value), quote=True)


def page(lang: str, title: str, body: str, user: str | None = None, csrf: str = "") -> str:
    rtl = lang == "ar"
    other = "en" if rtl else "ar"
    top = f'<a href="?lang={other}">{_e(t("settings.lang_other", lang))}</a>'
    if user:
        top += (f' · {_e(user)} <form method="post" action="/logout" class="inline">'
                f'<input type="hidden" name="csrf" value="{_e(csrf)}">'
                f'<button>{_e(t("settings.sign_out", lang))}</button></form>')  # fmt: skip
    return f"""<!doctype html><html lang="{lang}" dir="{"rtl" if rtl else "ltr"}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(title)}</title><style>
body{{font-family:system-ui,sans-serif;margin:16px;max-width:1100px;color:#111;background:#fff}}
header{{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px}}
table{{border-collapse:collapse;width:100%}} td,th{{border-bottom:1px solid #ddd;padding:6px;
text-align:start;vertical-align:top}} .inline{{display:inline}} .msg{{padding:8px;background:#eef}}
.err{{padding:8px;background:#fee}} input[type=text],input[type=password],input[type=number]{{
padding:4px}} @media (prefers-color-scheme: dark){{body{{color:#eee;background:#111}}
td,th{{border-color:#333}} .msg{{background:#223}} .err{{background:#422}}}}
</style></head><body><header><h1>{_e(t("settings.title", lang))}</h1><div>{top}</div></header>
{body}</body></html>"""


def login_page(lang: str, login_csrf: str, error: str = "") -> str:
    err = f'<p class="err">{_e(error)}</p>' if error else ""
    return page(
        lang,
        t("settings.title", lang),
        f"""{err}
<p>{_e(t("settings.login.help", lang))}</p>
<form method="post" action="/login">
<input type="hidden" name="csrf" value="{_e(login_csrf)}">
<label>{_e(t("settings.login.token", lang))}
<input type="password" name="token" autocomplete="off" required></label>
<button>{_e(t("settings.login.submit", lang))}</button></form>""",
    )


def terms_page(app: App, s: dict, lang: str, terms: list[dict]) -> str:
    csrf = _e(s["csrf"])
    flash, s["flash"] = s["flash"], None
    msg = ""
    if flash:
        kind, text = flash
        msg = f'<p class="{"err" if kind == "err" else "msg"}">{_e(text)}</p>'
    kinds = "".join(f'<option value="{k}">{_e(t("report.kind." + k, lang))}</option>'
                    for k in KINDS.values())  # fmt: skip
    add = f"""<h2>{_e(t("settings.add.title", lang))}</h2>
<form method="post" action="/add"><input type="hidden" name="csrf" value="{csrf}">
<select name="kind">{kinds}</select> <input type="text" name="value" maxlength="{rules.MAX_VALUE}"
required placeholder="{_e(t("settings.add.value", lang))}">
<button>{_e(t("settings.add.submit", lang))}</button>
</form>"""
    rows = []
    for term in terms:
        labels = {v.lower() for v in term["labels"]}
        boxes = " ".join(
            f'<label><input type="checkbox" name="alert" value="{_e(c)}"'
            f"{' checked' if f'alert:{c}' in labels else ''}> {_e(c)}</label>"
            for c in app.channels
        ) or _e(t("settings.no_channels", lang))
        sev = next((v.split(":", 1)[1] for v in labels if v.startswith("severity:")), "medium")
        sevs = "".join(f'<option value="{x}"{" selected" if x == sev else ""}>'
                       f'{_e(t("alert.sev." + x, lang))}</option>' for x in SEVERITIES)  # fmt: skip
        score = next((v.split(":", 1)[1] for v in labels if v.startswith("min-score:")), "")
        others = sorted(
            v for v in term["labels"] if v.lower() != WATCH_LABEL and not rules.is_rule(v)
        )
        kind = _e(t("report.kind." + term["kind"], lang))
        rows.append(f"""<tr><td>{kind}</td><td>{_e(term["value"])}
<br><small>{_e(", ".join(others))}</small></td><td>
<form method="post" action="/term"><input type="hidden" name="csrf" value="{csrf}">
<input type="hidden" name="id" value="{_e(term["id"])}">{boxes}<br>
<label>{_e(t("settings.severity", lang))} <select name="severity">{sevs}</select></label>
<label>{_e(t("settings.min_score", lang))} <input type="number" name="min_score" min="0" max="100"
value="{_e(score)}"></label> <button>{_e(t("settings.save", lang))}</button></form></td><td>
<form method="post" action="/unwatch"><input type="hidden" name="csrf" value="{csrf}">
<input type="hidden" name="id" value="{_e(term["id"])}">
<button>{_e(t("settings.unwatch", lang))}</button></form></td></tr>""")
    table = (f'<table><tr><th>{_e(t("settings.col.kind", lang))}</th><th>'
             f'{_e(t("settings.col.term", lang))}</th><th>{_e(t("settings.col.rules", lang))}</th>'
             f'<th></th></tr>{"".join(rows)}</table>' if rows
             else f'<p>{_e(t("settings.empty", lang))}</p>')  # fmt: skip
    body = (f'{msg}<p>{_e(t("settings.help", lang))}</p>{add}<h2>'
            f'{_e(t("settings.list.title", lang, n=len(terms)))}</h2>{table}')  # fmt: skip
    return page(lang, t("settings.title", lang), body, s["name"], s["csrf"])


def handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "hex703-settings"
        timeout = TIMEOUT

        def log_message(self, fmt, *args):  # no query strings or bodies in the log
            log.info(
                "%s %s %s", self.command, urlparse(self.path).path, args[1] if len(args) > 1 else ""
            )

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

        def _redirect(self, extra: dict | None = None) -> None:
            self._send(303, headers={"Location": "/", **(extra or {})})

        def _form(self) -> dict[str, list[str]] | None:
            raw = self.headers.get("Content-Length") or "0"
            if not raw.isdigit() or int(raw) > MAX_BODY:  # no negative, no text, no huge body
                return None
            return parse_qs(self.rfile.read(int(raw)).decode("utf-8", "replace"))

        def _host_ok(self) -> bool:
            """Only requests addressed to this page (DNS rebinding: another name pointing here)."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in app.hosts

        def _login(self, lang: str, status: int = 200, error: str = "") -> None:
            token = secrets.token_urlsafe(32)  # the sign-in form's CSRF token, also as a cookie
            cookie = f"{LOGIN_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict"
            self._send(status, login_page(lang, token, error), {"Set-Cookie": cookie})

        def do_GET(self):
            lang = self._lang()
            if not self._host_ok():
                return self._send(421, page(lang, "421", "<p>421</p>"))
            set_lang = {"Set-Cookie": f"hex703_lang={lang}; Path=/; SameSite=Strict"}
            if urlparse(self.path).path != "/":
                return self._send(404, page(lang, "404", "<p>404</p>"))
            s = app.session(self._cookie(COOKIE))
            if not s:
                return self._login(lang)
            try:
                terms = opencti.terms(s["api"])
            except Exception as e:
                s["flash"] = ("err", str(e))
                terms = []
            self._send(200, terms_page(app, s, lang, terms), set_lang)

        def do_POST(self):
            lang, path = self._lang(), urlparse(self.path).path
            if not self._host_ok():
                return self._send(421, page(lang, "421", "<p>421</p>"))
            form = self._form()
            if form is None:
                return self._send(413, page(lang, "413", "<p>413</p>"))
            if path == "/login":
                expected = self._cookie(LOGIN_COOKIE) or ""
                given = (form.get("csrf") or [""])[0]
                if not expected or not secrets.compare_digest(given, expected):
                    return self._login(lang, 403)  # a sign-in posted from another site
                try:
                    sid, _ = app.sign_in((form.get("token") or [""])[0].strip())
                except Exception:
                    return self._login(lang, 401, t("settings.login.failed", lang))
                return self._redirect(
                    {"Set-Cookie": f"{COOKIE}={sid}; Path=/; HttpOnly; SameSite=Strict"}
                )
            sid = self._cookie(COOKIE)
            s = app.session(sid)
            if not s:
                return self._redirect()
            if not secrets.compare_digest((form.get("csrf") or [""])[0], s["csrf"]):
                return self._send(403, page(lang, "403", "<p>403</p>"))
            if path == "/logout":
                app.end(sid)
                return self._redirect({"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})
            try:
                s["flash"] = ("msg", self._act(path, form, s, lang))
            except rules.FormError as e:
                s["flash"] = ("err", t(str(e), lang))
            except opencti.OpenCTIError as e:
                s["flash"] = ("err", t("settings.error.opencti", lang, error=e))
            except Exception as e:  # never drop the connection: the user sees an error instead
                log.error("%s failed: %s", path, type(e).__name__)
                s["flash"] = ("err", t("settings.error.opencti", lang, error=type(e).__name__))
            self._redirect()

        def _act(self, path: str, form: dict, s: dict, lang: str) -> str:
            api = s["api"]
            if path == "/add":
                entity, value = rules.new_term(form)
                opencti.add_term(api, entity, value)
                return t("settings.done.added", lang, value=value)
            term_id = (form.get("id") or [""])[0]
            term = next((x for x in opencti.terms(api) if x["id"] == term_id), None)
            if not term:  # only terms that are on the watchlist can be edited here
                raise rules.FormError("settings.error.no_term")
            if path == "/term":
                add, remove = rules.changes(list(term["labels"]), rules.wanted(form, app.channels))
                opencti.relabel(api, term_id, add, {v: term["labels"][v] for v in remove})
                return t("settings.done.saved", lang, value=term["value"])
            if path == "/unwatch":
                opencti.unwatch(api, term_id, term["labels"])
                return t("settings.done.unwatched", lang, value=term["value"])
            raise rules.FormError("settings.error.unknown")

    return Handler


def serve(app: App, host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), handler(app))
