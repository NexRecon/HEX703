import asyncio
import json
import logging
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
