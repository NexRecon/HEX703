import os
import stat

import pytest

from service_settings import setup
from service_settings.rules import FormError

TOKEN = "123456789:" + "A" * 35


def test_destinations_are_checked_and_tidied():
    assert setup.destinations(" telegram:-1001234567890 , LOG:owner,") == (
        "telegram:-1001234567890,log:owner"
    )
    for bad in ["", "telegram:@me", "sms:1", "log:a b", "telegram:1\nOTHER=x", "email:x", "log:"]:
        with pytest.raises(FormError):
            setup.destinations(bad)


def test_channel_names():
    assert setup.channel_name(" SOC ") == "soc"
    for bad in ["", "so-c", "a" * 33, "x=y"]:
        with pytest.raises(FormError):
            setup.channel_name(bad)


def test_set_channel_keeps_comments_and_other_lines():
    text = "# who\nALERT_CHANNEL_OWNER=log:owner\nALERT_CHANNEL_OWNER=log:dup\nX=1\n"
    assert (
        setup.set_channel(text, "owner", "telegram:-1")
        == "# who\nALERT_CHANNEL_OWNER=telegram:-1\nX=1\n"
    )
    assert setup.set_channel(text, "owner", None) == "# who\nX=1\n"
    assert setup.set_channel("# who\n", "soc", "log:soc") == "# who\nALERT_CHANNEL_SOC=log:soc\n"


def test_save_channel_rewrites_the_file_in_place(tmp_path):
    f = tmp_path / "alert-channels.env"
    f.write_text("# who\nALERT_CHANNEL_OWNER=log:owner\n")
    inode = f.stat().st_ino
    setup.save_channel(str(f), "soc", "telegram:-100")
    assert setup.configured(str(f)) == {"owner": "log:owner", "soc": "telegram:-100"}
    assert f.stat().st_ino == inode  # same file: a single-file mount sees it


def test_replace_bot_keeps_mode_600_and_refuses_other_shapes(tmp_path):
    f = tmp_path / "bot"
    f.write_text("CHANGE_ME\n")
    os.chmod(f, 0o600)
    assert not setup.bot_is_set(str(f))
    with pytest.raises(FormError):
        setup.replace_bot(str(f), "not a token\nX=1")
    setup.replace_bot(str(f), f"  {TOKEN} ")
    assert f.read_text() == TOKEN + "\n" and stat.S_IMODE(f.stat().st_mode) == 0o600
    assert setup.bot_is_set(str(f))
    assert not setup.bot_is_set(str(tmp_path / "missing"))


def test_send_test_needs_a_bot_for_telegram(tmp_path, monkeypatch):
    chans, bot = tmp_path / "c.env", tmp_path / "bot"
    chans.write_text("ALERT_CHANNEL_OWNER=telegram:-1,log:owner\n")
    bot.write_text("")
    with pytest.raises(FormError, match="no_bot"):
        setup.send_test(str(chans), str(bot), "en")
    bot.write_text(TOKEN)
    sent = []
    monkeypatch.setattr(setup.send, "telegram", lambda token: lambda chat, text: sent.append(
        (token, chat, text)))  # fmt: skip
    assert setup.send_test(str(chans), str(bot), "en,ar") == (2, [])
    assert [(tk, c) for tk, c, _ in sent] == [(TOKEN, "-1"), (TOKEN, "-1")]  # both languages


def test_send_test_tries_slack_and_email_with_alertings_senders(tmp_path, monkeypatch):  # #278
    chans, hooks = tmp_path / "c.env", tmp_path / "hooks"
    chans.write_text("ALERT_CHANNEL_SOC=slack:soc,slack:gone,email:soc@example.org\n")
    hooks.write_text("soc=https://hooks.example.org/T/B/x\n")
    monkeypatch.setenv("ALERT_SLACK_WEBHOOKS_FILE", str(hooks))
    monkeypatch.delenv("ALERT_SMTP_HOST", raising=False)  # e-mail not set up here
    posted = []

    class Session:
        def post(self, url, json, timeout):
            posted.append(url)
            return type("R", (), {"status_code": 200, "text": "ok", "headers": {}})()

    monkeypatch.setattr(setup.send.requests, "Session", Session)
    n, failed = setup.send_test(str(chans), str(tmp_path / "no-bot"), "en")  # no telegram: no bot
    assert n == 3 and posted == ["https://hooks.example.org/T/B/x"]
    assert [(k, a) for k, a, _, _ in failed] == [("slack", "gone"), ("email", "soc@example.org")]
    assert "no Slack webhook named 'gone'" in failed[0][3]
    assert failed[1][3].startswith("e-mail is not set up") and "hooks.example" not in str(failed)


def test_restart_posts_to_that_container_only():
    calls = []

    class Docker:
        def __init__(self, code):
            self.code = code

        def post(self, url, **kw):
            calls.append(url)
            return type("R", (), {"status_code": self.code})()

    setup.restart("http://proxy:2375", "hex703-alerting-1", Docker(204))
    assert calls == ["http://proxy:2375/containers/hex703-alerting-1/restart"]
    with pytest.raises(FormError):
        setup.restart("http://proxy:2375", "hex703-monitor-1", Docker(403))


def test_the_first_channel_creates_the_file(tmp_path):
    f = tmp_path / "alert-channels.env"
    assert setup.configured(str(f)) == {}
    setup.save_channel(str(f), "owner", "log:owner")
    assert setup.configured(str(f)) == {"owner": "log:owner"}
    assert f.read_text().startswith("# Who gets alerts")


def test_concurrent_saves_all_land_and_the_file_stays_clean(tmp_path):
    import threading

    f = tmp_path / "alert-channels.env"
    f.write_text("# who\n")
    names = [f"c{i}" for i in range(20)]
    threads = [threading.Thread(target=setup.save_channel,
                                args=(str(f), n, "log:" + n * (i % 3 + 1)))
               for i, n in enumerate(names)]  # fmt: skip
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert sorted(setup.configured(str(f))) == sorted(names) and "\0" not in f.read_text()


def test_a_secret_rewritten_in_place_holds_exactly_the_new_text(tmp_path):
    path = tmp_path / "token"
    setup.write_in_place(str(path), "a-long-first-value\n")
    setup.write_in_place(str(path), "short\n")  # written over the old text, the rest cut
    assert path.read_text() == "short\n"
    setup.write_in_place(str(path), "a-longer-value-than-before\n")
    assert path.read_text() == "a-longer-value-than-before\n"
