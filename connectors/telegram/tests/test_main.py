import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from telethon import errors
from telethon.tl.types import Channel, InputPeerChannel, PeerChannel, contacts

from connector_telegram import __main__ as main
from connector_telegram import collect, stix
from connector_telegram.chats import Chat
from hex_common.watchlist import Term

CHAT = Chat("channel--00000000-0000-4000-8000-000000000001", "test group", "testgroup")
TERMS = [Term("domain", "example.com")]
A, B = 1000000001, 1000000002


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setattr(
        main.settings, "secret", lambda name: "x" if name == "TELEGRAM_API_HASH" else ""
    )
    monkeypatch.setattr(main.settings, "get_int", lambda name, default=None: 1)


@pytest.fixture
def no_wait(monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real(0))


def telethon(answer):
    """The client as the connector makes it, Telethon's own code down to the sender."""

    class Sender:
        def send(self, request, ordered=False):
            future = asyncio.get_running_loop().create_future()
            reply = answer(request)
            if isinstance(reply, Exception):
                future.set_exception(reply)
            else:
                future.set_result(reply)
            return future

    client = main.telegram()
    client._sender = Sender()
    return client


def new_state():
    return collect.load_state(SimpleNamespace(is_file=lambda: False))


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize(
    "error",
    [
        errors.ServerError(None, "INTERNAL", 500),
        errors.RpcCallFailError(None),
        errors.TimedOutError(None, "Timeout", -503),
        errors.rpc_errors_dict["TIMEOUT"](None),
        errors.FloodWaitError(None, 1),  # short: Telethon waits and asks again
        errors.FloodWaitError(None, 9999),
        errors.AuthKeyUnregisteredError(None),
        errors.SessionRevokedError(None),
        errors.UserDeactivatedBanError(None),
        errors.AuthKeyDuplicatedError(None),
    ],
    ids=lambda e: type(e).__name__ if isinstance(e, Exception) else None,
)
def test_an_outage_or_a_refused_session_is_no_chats_problem(
    error, known, settings, no_wait, caplog
):
    async def passes():
        state, sent = new_state(), []
        if known:  # else the name is looked up, and that fails
            state["peers"] = {"testgroup": [A, 99]}
        client = collect.TextOnly(telethon(lambda request: error))
        for _ in range(4):
            await collect.poll(client, [CHAT], TERMS, state, sent.append, 50)
        return state, sent

    state, sent = asyncio.run(passes())
    assert sent == [] and state["problems"] == {"read": {}, "store": {}}
    errors_logged = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors_logged) == 4 and "test group" in errors_logged[0].message


def test_a_name_listed_again_is_looked_up_at_telegram_not_in_the_sessions_memory(settings):
    def channel(id):
        when = datetime(2026, 11, 17, tzinfo=UTC)
        return Channel(id, "x", None, when, access_hash=99, username="testgroup")

    async def resolve():
        new = contacts.ResolvedPeer(PeerChannel(B), [channel(B)], [])
        client = telethon(lambda request: new)
        client.session.process_entities([channel(A)])  # who had the name before
        return await collect.resolve(collect.TextOnly(client), CHAT)

    assert asyncio.run(resolve()) == InputPeerChannel(B, 99)


def test_what_opencti_refused_reaches_the_retry_list_and_the_state_file(
    settings, monkeypatch, tmp_path
):
    class Stop(Exception):
        pass

    class Telegram:
        lost = False

        def is_connected(self):
            return True

        async def connect(self):
            pass

        async def is_user_authorized(self):
            return True

        async def get_entity(self, ref):
            return Channel(A, "x", None, None, access_hash=99)

        async def iter_messages(self, peer, **kwargs):
            when = datetime(2026, 11, 17, tzinfo=UTC)
            yield SimpleNamespace(id=7, message="example.com", date=when, chat=None)

    def refuse(api, bundle):
        return [o["id"] for o in json.loads(bundle)["objects"] if o["type"] == "report"]

    async def stop(seconds):
        raise Stop

    path = tmp_path / "state.json"
    monkeypatch.setenv("TELEGRAM_STATE_FILE", str(path))
    monkeypatch.setattr(main, "telegram", Telegram)
    monkeypatch.setattr(main.pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(main.watchlist, "read", lambda api: TERMS)
    monkeypatch.setattr(main.chats, "read", lambda api: [CHAT])
    monkeypatch.setattr(main.countries, "read", lambda api: [])
    monkeypatch.setattr(main.stix_import, "import_bundle", refuse)
    monkeypatch.setattr(main.asyncio, "sleep", stop)
    with pytest.raises(Stop):
        asyncio.run(main.run())
    assert json.loads(path.read_text())["refused"] == {f"-100{A}": [7]}


@pytest.mark.parametrize("kind", ["read", "store"])
def test_note_text_exists_in_both_languages(kind):
    from hex_common.i18n import load

    assert stix.problem(CHAT, kind, "2026-11-17T09:00:00Z", "why").content
    assert all(f"telegram.problem.{kind}" in load(lang) for lang in ("en", "ar"))


class Silent:
    """A sender whose connection is gone: it takes requests and never answers."""

    def send(self, request, ordered=False):
        return asyncio.get_running_loop().create_future()


@pytest.mark.parametrize("known", [True, False])
def test_a_request_without_an_answer_ends_and_keeps_the_position(
    known, settings, monkeypatch, caplog
):
    monkeypatch.setattr(main, "REQUEST_SECONDS", 0.01)

    async def one_pass():
        state = new_state()
        state["positions"] = {f"-100{A}": 41}
        if known:
            state["peers"] = {"testgroup": [A, 99]}
        client = main.telegram()
        client._sender = Silent()
        poll = collect.poll(collect.TextOnly(client), [CHAT], TERMS, state, print, 50)
        assert await asyncio.wait_for(poll, 5) == 0
        return client, state

    client, state = asyncio.run(one_pass())
    assert client.lost and state["positions"] == {f"-100{A}": 41}
    assert state["problems"] == {"read": {}, "store": {}}  # says nothing about the chat
    assert any(r.levelno == logging.ERROR and "TimeoutError" in r.message for r in caplog.records)


def test_a_dropped_connection_marks_the_client_as_lost_but_a_refusal_does_not(settings):
    async def call(error):
        client = telethon(lambda request: error)
        with pytest.raises(type(error)):
            await client(contacts_request())
        return client.lost

    def contacts_request():
        from telethon.tl.functions.contacts import ResolveUsernameRequest

        return ResolveUsernameRequest("testgroup")

    assert asyncio.run(call(ConnectionError("Cannot send requests while disconnected")))
    assert not asyncio.run(call(errors.ChannelPrivateError(None)))


class Fake:
    made: list = []

    def __init__(self, authorized=True, hang=""):
        self.lost, self.up, self.calls = False, False, []
        self.authorized, self.hang = authorized, hang
        Fake.made.append(self)

    async def _do(self, name):
        self.calls.append(name)
        if self.hang == name:
            await asyncio.Event().wait()

    def is_connected(self):
        return self.up

    async def connect(self):
        await self._do("connect")
        self.up = True

    async def disconnect(self):
        await self._do("disconnect")
        self.up = False

    async def is_user_authorized(self):
        return self.authorized


@pytest.mark.parametrize("how", ["lost", "down", "fine"])
def test_only_a_lost_connection_gets_a_new_client(how, monkeypatch):
    monkeypatch.setattr(Fake, "made", [])
    monkeypatch.setattr(main, "telegram", Fake)

    async def twice():
        first = await main.connected(None)
        first.lost, first.up = how == "lost", how != "down"
        return first, await main.connected(first)

    first, second = asyncio.run(twice())
    assert (second is first) == (how == "fine")
    assert ("disconnect" in first.calls) == (how != "fine")
    assert second.calls == ["connect"] and not second.lost


@pytest.mark.parametrize("hang", ["connect", "disconnect"])
def test_connecting_again_never_hangs(hang, monkeypatch):
    monkeypatch.setattr(main, "REQUEST_SECONDS", 0.01)
    monkeypatch.setattr(Fake, "made", [])
    monkeypatch.setattr(main, "telegram", lambda: Fake(hang=hang))
    old = Fake(hang="disconnect")

    async def again():
        return await asyncio.wait_for(main.connected(old), 5)

    if hang == "connect":
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            asyncio.run(again())
        assert time.monotonic() - start < 2  # its own limit, not the test's
        assert Fake.made[-1].calls == ["connect", "disconnect"]
    else:
        assert asyncio.run(again()) is Fake.made[-1]


def test_a_session_that_is_not_logged_in_is_said_and_closed(monkeypatch):
    monkeypatch.setattr(main, "telegram", lambda: Fake(authorized=False))
    with pytest.raises(main.settings.SettingsError):
        asyncio.run(main.connected(None))
    assert Fake.made[-1].calls == ["connect", "disconnect"]


def test_after_a_lost_connection_the_next_pass_uses_a_new_client_and_reads_on(
    settings, monkeypatch, tmp_path, caplog
):
    class Stop(Exception):
        pass

    used, passes = [], []

    class Telegram(Fake):
        async def get_entity(self, ref):
            return Channel(A, "x", None, None, access_hash=99)

        async def iter_messages(self, peer, **kwargs):
            used.append(self)
            if len(Fake.made) == 1:
                self.lost = True
                raise TimeoutError
            when = datetime(2026, 11, 17, tzinfo=UTC)
            yield SimpleNamespace(id=7, message="example.com", date=when, chat=None)

    async def sleep(seconds):
        passes.append(seconds)
        if len(passes) == 2:
            raise Stop

    path = tmp_path / "state.json"
    monkeypatch.setattr(Fake, "made", [])
    monkeypatch.setenv("TELEGRAM_STATE_FILE", str(path))
    monkeypatch.setattr(main, "telegram", Telegram)
    monkeypatch.setattr(main.pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(main.watchlist, "read", lambda api: TERMS)
    monkeypatch.setattr(main.chats, "read", lambda api: [CHAT])
    monkeypatch.setattr(main.countries, "read", lambda api: [])
    monkeypatch.setattr(main.stix_import, "import_bundle", lambda api, bundle: [])
    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(Stop):
        asyncio.run(main.run())
    assert len(used) == 2 and used[0] is not used[1]
    assert json.loads(path.read_text())["positions"] == {f"-100{A}": 7}
    assert "connection to Telegram lost" in caplog.text


@pytest.mark.parametrize(
    ("listed", "error", "beats"),
    [(1, None, 1), (1, "refused", 0), (2, "refused once", 1), (1, "gone", 1), (0, None, 1)],
)
def test_a_pass_telegram_gave_nothing_in_is_not_a_completed_pass(
    listed, error, beats, settings, monkeypatch, tmp_path
):
    class Stop(Exception):
        pass

    class Telegram:
        lost = False
        asked = 0

        def is_connected(self):
            return True

        async def connect(self):
            pass

        async def is_user_authorized(self):
            return True

        async def get_entity(self, ref):
            return Channel(A, "x", None, None, access_hash=99)

        async def iter_messages(self, peer, **kwargs):
            Telegram.asked += 1
            if error == "refused" or (error == "refused once" and Telegram.asked == 1):
                raise errors.AuthKeyDuplicatedError(None)
            if error == "gone":  # one chat's own problem: Telegram answered
                raise errors.ChannelPrivateError(None)
            for _ in ():
                yield

    async def stop(seconds):
        raise Stop

    done = []
    monkeypatch.setenv("TELEGRAM_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(main, "telegram", Telegram)
    monkeypatch.setattr(main.pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(main.watchlist, "read", lambda api: TERMS)
    monkeypatch.setattr(main.chats, "read", lambda api: [CHAT] * listed)
    monkeypatch.setattr(main.countries, "read", lambda api: [])
    monkeypatch.setattr(main.heartbeat, "beat", done.append)
    started = []
    monkeypatch.setattr(main.heartbeat, "start", started.append)
    monkeypatch.setattr(main.asyncio, "sleep", stop)
    with pytest.raises(Stop):
        asyncio.run(main.run())
    assert len(done) == beats
    assert started == [1]  # the settings fixture's TELEGRAM_POLL_SECONDS


@pytest.mark.parametrize("fails", ["connect", "login"])
def test_a_first_connection_that_fails_is_a_failed_pass_not_a_restart(
    fails, settings, monkeypatch, tmp_path, caplog
):
    class Stop(Exception):
        pass

    class Telegram:
        lost = False

        async def connect(self):
            if fails == "connect":
                raise TimeoutError

        async def is_user_authorized(self):
            return False

        async def disconnect(self):
            pass

    passes, done = [], []

    async def sleep(seconds):
        passes.append(seconds)
        if len(passes) == 2:
            raise Stop

    monkeypatch.setenv("TELEGRAM_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(main, "telegram", Telegram)
    monkeypatch.setattr(main.pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(main.heartbeat, "beat", done.append)
    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(Stop):
        asyncio.run(main.run())
    assert len(passes) == 2 and done == []
    assert caplog.text.count("pass skipped") == 2


@pytest.mark.parametrize("missing", ["TELEGRAM_API_HASH", "TELEGRAM_SESSION", "TELEGRAM_API_ID"])
def test_a_missing_telegram_setting_still_refuses_to_start(
    missing, settings, monkeypatch, tmp_path
):
    def read(name, default=None):
        if name == missing:
            raise main.settings.SettingsError(name)
        return 1

    async def sleep(seconds):
        raise AssertionError("started")

    monkeypatch.setenv("TELEGRAM_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(main.pycti, "OpenCTIApiClient", lambda *a, **k: None)
    monkeypatch.setattr(main.settings, "secret", read)
    monkeypatch.setattr(main.settings, "get_int", read)
    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    with pytest.raises(main.settings.SettingsError, match=missing):
        asyncio.run(main.run())
