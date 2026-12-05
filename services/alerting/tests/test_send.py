import json
import re
import smtplib
import ssl
from pathlib import Path

import pytest

from service_alerting import __main__ as app
from service_alerting import record, send
from service_alerting.rules import Alert

ROOT = Path(__file__).resolve().parents[3]
TG = {"soc": [("telegram", "-100")]}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Chat:
    def __init__(self, fail=None):
        self.got, self.fail = [], fail

    def __call__(self, chat, text):
        if self.fail:
            raise self.fail
        self.got.append((chat, text))


def box(chat, per_minute=3):
    clock = Clock()
    return send.Outbox({"telegram": chat}, per_minute, "en", clock=clock), clock


def test_alerts_within_the_rate_go_out_one_by_one():
    chat = Chat()
    b, _ = box(chat)
    b.put(TG, "alert 1", "line 1")
    b.put(TG, "alert 2", "line 2")
    b.flush()
    assert chat.got == [("-100", "alert 1"), ("-100", "alert 2")]
    b.flush()
    assert len(chat.got) == 2  # sent once


def test_a_burst_becomes_one_digest_and_the_minute_is_respected():
    chat = Chat()
    b, clock = box(chat, per_minute=3)
    for i in range(20):
        b.put(TG, f"alert {i}", f"line {i}")
    b.flush()
    assert len(chat.got) == 1
    digest = chat.got[0][1]
    assert digest.startswith("🔔 HEX703: 20 alerts at once")
    assert "line 0" in digest and "line 14" in digest and "line 15" not in digest
    assert "…and 5 more" in digest
    for i in range(3):
        b.put(TG, f"next {i}", f"n{i}")
    b.flush()  # 2 slots left this minute, 3 waiting: a digest of 3
    assert len(chat.got) == 2 and chat.got[1][1].startswith("🔔 HEX703: 3 alerts at once")
    b.put(TG, "third", "t")
    b.flush()  # the minute's last slot
    b.put(TG, "later", "l")
    b.flush()
    assert len(chat.got) == 3  # this minute is full
    clock.now += 60
    b.flush()
    assert chat.got[-1] == ("-100", "later")


def test_a_failed_send_stays_queued_and_waits_for_retry_after():
    chat = Chat(fail=send.SendError("Telegram refused: Too Many Requests", retry_after=40))
    b, clock = box(chat)
    b.put(TG, "alert 1", "line 1")
    b.flush()
    chat.fail = None
    clock.now += 35
    b.flush()
    assert chat.got == []  # still holding (retry_after 40)
    clock.now += 10
    b.flush()
    assert chat.got == [("-100", "alert 1")]


def test_a_failure_midway_keeps_only_the_unsent():
    sent = []

    def flaky(chat, text):
        if text == "alert 2":
            raise send.SendError("down")
        sent.append(text)

    b, clock = box(flaky)
    b.put(TG, "alert 1", "l1")
    b.put(TG, "alert 2", "l2")
    b.flush()
    assert sent == ["alert 1"] and b.queue["telegram", "-100"] == [("alert 2", "l2")]


def test_log_and_not_yet_supported_kinds_are_not_queued(caplog):
    caplog.set_level("INFO")
    b, _ = box(Chat())
    b.put({"a": [("log", "owner")], "b": [("slack", "soc")]}, "text", "line")
    assert not any(b.queue.values())
    assert "log:owner" in caplog.text and "no sender for slack" in caplog.text


class Resp:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class Session:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.posts = answer, error, []

    def post(self, url, json, timeout):
        self.posts.append((url, json))
        if self.error:
            raise self.error
        return Resp(self.answer)


def test_telegram_sends_and_never_leaks_the_token_in_errors():
    ok = Session({"ok": True})
    send.telegram("123:SECRET", ok)("-100", "x" * 5000)
    url, body = ok.posts[0]
    assert url == "https://api.telegram.org/bot123:SECRET/sendMessage"
    assert body["chat_id"] == "-100" and len(body["text"]) == send.LIMIT
    err = ConnectionError("HTTPSConnectionPool url: /bot123:SECRET/sendMessage")
    for s in (Session(error=err), Session({"ok": False, "description": "Too Many Requests",
                                           "parameters": {"retry_after": 7}})):  # fmt: skip
        try:
            send.telegram("123:SECRET", s)("-100", "hi")
        except send.SendError as e:
            assert "SECRET" not in str(e)
            last = e
    assert last.retry_after == 7


def test_test_command_sends_each_destination_in_both_languages():
    chat = Chat()
    known = {"owner": [("log", "me"), ("telegram", "-100")], "soc": [("email", "x@y")]}
    assert send.test(known, {"telegram": chat}) == 2  # no email sender given: a failure
    texts = [text for _, text in chat.got]
    assert texts[0].startswith("✅ HEX703 test alert")
    assert "\u062a\u062c\u0631\u064a\u0628\u064a" in texts[1]  # the Arabic text
    assert send.test(known, {"telegram": Chat(fail=send.SendError("no"))}) == 4
    assert send.test({"owner": [("log", "me"), ("telegram", "-100")]}, {"telegram": Chat()}) == 0
    results = []  # #278: each send, with the reason it failed
    assert send.test(known, {"telegram": Chat(fail=send.SendError("no"))}, ("en",), results) == 2
    assert results == [("log", "me", "en", None), ("telegram", "-100", "en", "no"),
                       ("email", "x@y", "en", "no sender for email here")]  # fmt: skip


REPORT = "report--5b1c8ab2-0000-4000-8000-000000000001"
AMBER = "marking-definition--f88d31f6-486f-44da-b317-01333bde0b82"  # TLP:AMBER


class OpenCTI:
    def __init__(self, fail=False):
        self.bundles, self.fail = [], fail
        self.stix2 = self

    import_item = None  # pycti's, swapped by hex_common.stix_import

    def import_bundle_from_json(self, bundle, update):
        if self.fail:
            raise RuntimeError("OpenCTI down")
        self.bundles.append(json.loads(bundle))
        return [{"id": o["id"], "type": o["type"]} for o in json.loads(bundle)["objects"]], []


def notes(api):
    return [o for b in api.bundles for o in b["objects"] if o["type"] == "note"]


def test_telegram_gets_only_the_code_while_opencti_gets_the_details(tmp_path):
    b, _ = box(Chat())
    api = OpenCTI()
    codes = record.Codes(str(tmp_path / "codes.json"))
    deliver = app.delivery("https://cti.local", b, "en", api, codes)
    alert = Alert("k", "domain 'example.com'", ("soc",), "Report", "Leak at example.com", "id-1",
                  None, severity="critical", kind="domain", stix_id=REPORT,
                  markings=(AMBER,))  # fmt: skip
    deliver(alert, TG)
    deliver(alert, TG, stored=True)
    (short, line), (short2, _) = b.queue["telegram", "-100"]
    assert (
        short == "🔔 HEX703 C-1: critical alert on a watchlist term (domain). Details in OpenCTI."
    )
    assert short2.startswith("🔔 HEX703 C-2:") and line == "• C-1: critical, domain term"
    for text in (short, line):  # nothing about the company leaves through Telegram
        assert "example.com" not in text and "Leak" not in text and "cti.local" not in text
    n1, n2 = notes(api)
    assert n1["abstract"] == "[C-1] domain 'example.com' matched Report \"Leak at example.com\""
    assert (
        "https://cti.local/dashboard/id/id-1" in n1["content"] and "already stored" in n2["content"]
    )
    assert n1["object_refs"] == [REPORT] and n1["labels"] == ["hex-alert", "sev:critical"]
    assert n1["object_marking_refs"] == [AMBER]
    assert n1["created_by_ref"] == record.AUTHOR.id


@pytest.mark.parametrize("opencti", ["down", "rejects"])
def test_an_alert_waits_for_its_note_then_goes_out_without_it(
    tmp_path, caplog, monkeypatch, opencti
):
    if opencti == "rejects":  # pycti reports an unreachable OpenCTI this way too (#189)
        monkeypatch.setattr(
            record.stix_import, "import_bundle", lambda api, b: [json.loads(b)["objects"][1]["id"]]
        )
    b, _ = box(Chat())
    deliver = app.delivery("u", b, "en", OpenCTI(fail=opencti == "down"),
                           record.Codes(str(tmp_path / "c")))  # fmt: skip
    alert = Alert("k", "keyword 'x'", ("soc",), "Report", "R", "id", 5, stix_id=REPORT)
    for _ in range(app.NOTE_TRIES - 1):  # handle() marks nothing raised: the event comes again
        with pytest.raises(app.NoteNotStored):
            deliver(alert, TG)
        assert not any(b.queue.values())
    deliver(alert, TG)  # never stalls the stream for good
    assert b.queue["telegram", "-100"][0][0].startswith("🔔 HEX703 M-3:")
    assert (
        "note not stored in OpenCTI" in caplog.text
        and "sent without its OpenCTI note" in caplog.text
    )


def test_an_alert_whose_note_is_stored_goes_out_at_once(tmp_path):
    api, (b, _) = OpenCTI(), box(Chat())
    deliver = app.delivery("u", b, "en", api, record.Codes(str(tmp_path / "c")))
    deliver(Alert("k", "keyword 'x'", ("soc",), "Report", "R", "id", 5, stix_id=REPORT), TG)
    assert len(notes(api)) == 1 and b.queue["telegram", "-100"]


def test_a_note_with_bad_data_is_logged_and_the_code_still_goes_out(tmp_path, caplog):
    b, _ = box(Chat())
    deliver = app.delivery("u", b, "en", OpenCTI(), record.Codes(str(tmp_path / "c")))
    deliver(Alert("k", "keyword 'x'", ("soc",), "Report", "R", "id", 5, stix_id="bad"), TG)
    assert b.queue["telegram", "-100"] and "M-1: no note (its data)" in caplog.text


def test_codes_run_on_across_restarts_and_carry_the_severity_letter(tmp_path):
    path = str(tmp_path / "codes.json")
    c = record.Codes(path)
    assert [c.next("critical"), c.next("high"), c.next("medium")] == ["C-1", "H-2", "M-3"]
    assert record.Codes(path).next("high") == "H-4"
    assert record.Codes(str(tmp_path / "s.json"), prefix="S").next("critical") == "C-S1"


def test_every_alert_string_has_both_texts():
    src = "".join(p.read_text() for p in (ROOT / "services/alerting/src").rglob("*.py"))
    used = set(re.findall(r'"((?:alert|health)\.[a-z_.]+)"', src))
    used |= {f"alert.sev.{s}" for s in record.LETTERS}  # built from the severity
    used |= {f"{w}.abstract" for w in ("alert.stack", "alert.stack.ok")}
    en = json.loads((ROOT / "locales/en.json").read_text())
    ar = json.loads((ROOT / "locales/ar.json").read_text(encoding="utf-8"))
    assert used and used <= en.keys() and used <= ar.keys(), sorted(used - en.keys())


def test_unsent_alerts_survive_a_restart(tmp_path):
    path = str(tmp_path / "outbox.json")
    down = Chat(fail=send.SendError("Telegram not reached (ConnectionError)"))
    b = send.Outbox({"telegram": down}, 20, "en", clock=Clock(), path=path)
    b.put(TG, "alert 1", "line 1")
    b.flush()  # fails: kept
    chat = Chat()
    again = send.Outbox({"telegram": chat}, 20, "en", clock=Clock(), path=path, known=TG)
    again.flush()
    assert chat.got == [("-100", "alert 1")]
    third = send.Outbox({"telegram": Chat()}, 20, "en", clock=Clock(), path=path, known=TG)
    assert not any(third.queue.values())  # sent ones are not kept


def test_sending_happens_outside_the_lock():
    seen = []
    b, _ = box(lambda chat, text: seen.append(b.lock.locked()))
    b.put(TG, "alert", "line")
    b.flush()
    assert seen == [False]  # put() from the stream is never blocked by a slow Telegram


def test_a_permanent_refusal_keeps_the_alert_and_retries_it_slowly(caplog):
    chat = Chat(fail=send.SendError("Telegram refused (403): bot was kicked", permanent=True))
    b, clock = box(chat)
    b.put(TG, "alert 1", "l1")
    b.flush()
    assert b.queue["telegram", "-100"] == [("alert 1", "l1")]  # kept, not dropped
    assert "refused, kept, retried in 600 s" in caplog.text
    chat.fail = None  # the bot is added back to the chat
    clock.now += 599
    b.flush()
    assert chat.got == []
    clock.now += 1
    b.flush()
    assert chat.got == [("-100", "alert 1")] and not any(b.queue.values())


def test_an_unexpected_error_holds_and_never_resends():
    sent = []

    def odd(chat, text):
        if text == "alert 2":
            raise ValueError("not JSON")
        sent.append(text)

    b, clock = box(odd)
    b.put(TG, "alert 1", "l1")
    b.put(TG, "alert 2", "l2")
    b.flush()
    b.flush()  # held: no busy retry every second
    assert sent == ["alert 1"] and b.queue["telegram", "-100"] == [("alert 2", "l2")]


def test_a_full_queue_counts_alerts_instead_of_dropping_them(monkeypatch, tmp_path):
    monkeypatch.setattr(send, "MAX_QUEUED", 3)
    path = str(tmp_path / "outbox.json")
    b = send.Outbox({"telegram": Chat(fail=send.SendError("down"))}, 3, "en", clock=Clock(),
                    path=path)  # fmt: skip
    for i in range(5):
        b.put(TG, f"a{i}", f"l{i}")
    assert [x for x, _ in b.queue["telegram", "-100"]] == ["a0", "a1", "a2"]
    chat = Chat()
    again = send.Outbox({"telegram": chat}, 3, "en", clock=Clock(), path=path, known=TG)
    again.flush()  # the count survives a restart
    ((_, digest),) = chat.got
    assert digest.startswith("🔔 HEX703: 5 alerts at once") and "…and 2 more" in digest
    assert again.extra["telegram", "-100"] == 0 and not any(again.queue.values())


def test_a_burst_is_gathered_then_sent_as_one_digest():
    chat = Chat()
    clock = Clock()
    b = send.Outbox({"telegram": chat}, 20, "en", clock=clock, group=30)
    b.put(TG, "alert 0", "line 0")
    b.flush()
    assert chat.got == []  # gathering
    clock.now += 10
    for i in range(1, 40):  # one run of 40 posts
        b.put(TG, f"alert {i}", f"line {i}")
    clock.now += 20
    b.flush()
    ((_, digest),) = chat.got
    assert digest.startswith("🔔 HEX703: 40 alerts at once")
    b.put(TG, "alone", "l")  # a single alert later still goes out as itself
    clock.now += 30
    b.flush()
    assert chat.got[-1] == ("-100", "alone")


def test_telegram_marks_permanent_errors():
    s = Session({"ok": False, "error_code": 400, "description": "Bad Request: chat not found"})
    try:
        send.telegram("t", s)("-1", "x")
    except send.SendError as e:
        assert e.permanent
    s = Session({"ok": False, "error_code": 429, "parameters": {"retry_after": 5}})
    try:
        send.telegram("t", s)("-1", "x")
    except send.SendError as e:
        assert not e.permanent and e.retry_after == 5


def test_saved_alerts_for_a_removed_destination_are_not_sent(tmp_path):
    path = str(tmp_path / "outbox.json")
    down = Chat(fail=send.SendError("down"))
    b = send.Outbox({"telegram": down}, 20, "en", clock=Clock(), path=path, known=TG)
    b.put(TG, "alert 1", "line 1")
    b.flush()
    chat = Chat()  # the chat was taken out of alert-channels.env meanwhile
    later = send.Outbox({"telegram": chat}, 20, "en", clock=Clock(), path=path, known={})
    later.flush()
    assert chat.got == [] and not any(later.queue.values())


def test_messages_stay_saved_while_they_are_being_sent(tmp_path):
    path = tmp_path / "outbox.json"
    seen = []
    b = send.Outbox({"telegram": lambda c, t: seen.append(path.read_text())}, 20, "en",
                    clock=Clock(), path=str(path), known=TG)  # fmt: skip
    b.put(TG, "alert 1", "line 1")
    b.flush()
    assert "alert 1" in seen[0]  # a crash mid-send would not lose it
    assert "alert 1" not in path.read_text()  # sent: gone


def test_alert_lang_is_en_ar_or_both_and_nothing_else():
    assert send.languages("en") == ("en",) and send.languages(" en, ar ") == ("en", "ar")
    for bad in ("", "fr", "en,de"):
        try:
            send.languages(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_one_language_or_both_in_one_message(tmp_path):
    for langs, parts in (("en", 1), ("ar", 1), ("en,ar", 2)):
        b = send.Outbox({"telegram": Chat()}, 20, langs, clock=Clock())
        deliver = app.delivery("u", b, langs, OpenCTI(), record.Codes(str(tmp_path / langs)))
        deliver(Alert("k", "keyword 'x'", ("soc",), "Report", "R", "id", 5, kind="keyword"), TG)
        ((short, _),) = b.queue["telegram", "-100"]
        assert short.count("HEX703 M-1") == parts
        assert ("Details in OpenCTI" in short) == ("en" in langs)


def test_the_test_command_follows_alert_lang():
    chat = Chat()
    assert send.test({"o": [("telegram", "-100")]}, {"telegram": chat}, ("ar",)) == 0
    assert len(chat.got) == 1 and "HEX703 test alert" not in chat.got[0][1]


def test_a_victim_alert_says_so_in_telegram_and_first_in_the_note(tmp_path):
    b, _ = box(Chat())
    api = OpenCTI()
    deliver = app.delivery("u", b, "en", api, record.Codes(str(tmp_path / "c")))
    alert = Alert("k", "organization 'Acme Corp'", ("soc",), "Report",
                  "lockbit has published a new victim: Acme Corp", "id", 100, severity="critical",
                  kind="organization", stix_id=REPORT, victim=True)  # fmt: skip
    deliver(alert, TG)
    ((short, _),) = b.queue["telegram", "-100"]
    assert short == ("🔔 HEX703 C-1: critical alert (ransomware victim post) on a watchlist "
                     "term (organization). Details in OpenCTI.")  # fmt: skip
    assert "Acme" not in short and "lockbit" not in short
    assert notes(api)[0]["content"].startswith("Ransomware victim post:")


class Answer:
    def __init__(self, status, text="", headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}


class Hooks:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.posts = answer or Answer(200, "ok"), error, []

    def post(self, url, json, timeout):
        self.posts.append((url, json))
        if self.error:
            raise self.error
        return self.answer


SECRET_HOOK = "https://hooks.slack.com/services/T0/B0/SECRETPART"


def test_slack_webhooks_are_read_one_per_line():
    raw = (f"soc={SECRET_HOOK}\n\n# a comment = x\n#it = https://h/2 \nbad line\n=nothing\n"
           "ops=CHANGE_ME\nold=http://h/3\n")  # fmt: skip
    assert send.webhooks(raw) == {"soc": SECRET_HOOK, "#it": "https://h/2"}


def test_slack_posts_to_the_named_webhook_and_never_leaks_it():
    ok = Hooks()
    send.slack({"soc": SECRET_HOOK}, ok)("soc", "x" * 50_000)
    url, body = ok.posts[0]
    assert url == SECRET_HOOK and len(body["text"]) == send.SLACK_LIMIT
    cases = [
        (Hooks(error=ConnectionError(f"pool url: {SECRET_HOOK}")), False, 0),
        (Hooks(Answer(429, headers={"Retry-After": "12"})), False, 12),
        (Hooks(Answer(429, headers={"Retry-After": "Wed, 02 Dec 2026 10:00:00 GMT"})), False, 30),
        (Hooks(Answer(404, "no_service")), True, 0),
        (Hooks(Answer(500, "oops")), False, 0),
    ]
    for session, permanent, retry in cases:
        with pytest.raises(send.SendError) as e:
            send.slack({"soc": SECRET_HOOK}, session)("soc", "hi")
        assert "SECRET" not in str(e.value)
        assert e.value.permanent == permanent and e.value.retry_after == retry
    with pytest.raises(send.SendError) as e:
        send.slack({"soc": SECRET_HOOK}, Hooks())("other", "hi")
    assert e.value.permanent and "other" in str(e.value)


class FakeSMTP:
    def __init__(self, fail=None, quit_fails=False):
        self.fail, self.quit_fails, self.log, self.sent = fail, quit_fails, [], []
        outer = self

        class Conn:
            def __init__(self, host, port, timeout, context=None):
                outer.log.append(("ssl" if context else "plain", host, port))

            def quit(self):
                outer.log.append("quit")
                if outer.quit_fails:
                    raise smtplib.SMTPServerDisconnected("gone")

            def close(self):
                outer.log.append("close")

            def starttls(self, context):
                outer.log.append("starttls")

            def login(self, user, password):
                outer.log.append(("login", user))
                if outer.fail:
                    raise outer.fail

            def send_message(self, msg):
                outer.sent.append(msg)

        self.SMTP = self.SMTP_SSL = Conn


def test_email_uses_starttls_or_tls_and_logs_in_only_with_a_user():
    smtp = FakeSMTP()
    send.email("mail.example.org", 587, "hex@example.org", "hex", "pw", smtp)(
        "a@example.org", "🔔 HEX703 C-1: x\nmore"
    )
    assert smtp.log == [("plain", "mail.example.org", 587), "starttls", ("login", "hex"), "quit"]
    msg = smtp.sent[0]
    assert msg["To"] == "a@example.org" and msg["From"] == "hex@example.org"
    assert msg["Subject"] == "🔔 HEX703 C-1: x" and "more" in msg.get_content()
    assert msg["Date"] and msg["Message-ID"].endswith("@example.org>")
    smtp = FakeSMTP()
    send.email("mail.example.org", 465, "hex@example.org", smtp=smtp)("a@example.org", "hi")
    assert smtp.log == [("ssl", "mail.example.org", 465), "quit"]


def test_email_errors_never_carry_the_password_and_a_refusal_is_permanent():
    bad = FakeSMTP(fail=smtplib.SMTPAuthenticationError(535, b"bad pw SECRETPW"))
    with pytest.raises(send.SendError) as e:
        send.email("h", 587, "f@x.org", "u", "SECRETPW", bad)("a@x.org", "hi")
    assert e.value.permanent and "SECRETPW" not in str(e.value)
    down = FakeSMTP(fail=OSError("connection refused"))
    with pytest.raises(send.SendError) as e:
        send.email("h", 587, "f@x.org", "u", "pw", down)("a@x.org", "hi")
    assert not e.value.permanent
    for fail in (
        smtplib.SMTPDataError(550, b"policy"),
        smtplib.SMTPNotSupportedError(),
        ssl.SSLCertVerificationError("certificate verify failed"),  # an untrusted company CA
    ):
        with pytest.raises(send.SendError) as e:  # will not change soon: retried slowly
            send.email("h", 587, "f@x.org", "u", "pw", FakeSMTP(fail=fail))("a@x.org", "hi")
        assert e.value.permanent
    with pytest.raises(send.SendError) as e:  # a 4xx is worth a quick retry
        send.email(
            "h", 587, "f@x.org", "u", "pw", FakeSMTP(fail=smtplib.SMTPDataError(451, b"later"))
        )("a@x.org", "hi")
    assert not e.value.permanent


def test_a_message_taken_is_not_sent_again_when_the_goodbye_fails():
    smtp = FakeSMTP(quit_fails=True)
    send.email("h", 587, "f@x.org", smtp=smtp)("a@x.org", "hi")  # no error: it was sent
    assert len(smtp.sent) == 1 and smtp.log[-2:] == ["quit", "close"]


def test_senders_read_each_kind_only_when_used_and_a_kind_set_up_wrong_stays_apart(
    tmp_path, monkeypatch, caplog
):
    hooks = tmp_path / "hooks"
    hooks.write_text(f"soc={SECRET_HOOK}\n")
    monkeypatch.setenv("ALERT_SLACK_WEBHOOKS_FILE", str(hooks))
    monkeypatch.delenv("ALERT_SMTP_HOST", raising=False)
    assert send.senders({"a": [("log", "x")]}) == {}
    got = send.senders({"a": [("slack", "soc"), ("email", "a@example.org")]})
    assert set(got) == {"slack", "email"}
    with pytest.raises(send.SendError) as e:  # no SMTP host: this kind fails on its own
        got["email"]("a@example.org", "hi")
    assert e.value.permanent and "ALERT_SMTP_HOST" in str(e.value)
    assert "email destinations cannot be sent" in caplog.text
    hooks.write_text("soc=hooks.slack.com/services/SECRET\n")
    send.senders({"a": [("slack", "soc")]})
    assert "ignored, their value is not an https:// URL: soc" in caplog.text
    assert "SECRET" not in caplog.text
    hooks.write_text("")
    with pytest.raises(send.SendError) as e:  # an empty webhook file
        send.senders({"a": [("slack", "soc")]})["slack"]("soc", "hi")
    assert e.value.permanent and "SECRET" not in str(e.value)


def test_slack_and_email_alerts_go_through_the_same_queue_and_digest():
    hook, mail = Chat(), Chat()
    clock = Clock()
    b = send.Outbox({"slack": hook, "email": mail}, 3, "en", clock=clock)
    dests = {"soc": [("slack", "soc"), ("email", "a@example.org")]}
    for i in range(5):
        b.put(dests, f"text {i}", f"line {i}")
    clock.now += send.GROUP_SECONDS
    b.flush()
    for got in (hook.got, mail.got):
        assert len(got) == 1 and "line 0" in got[0][1] and "line 4" in got[0][1]  # one digest
