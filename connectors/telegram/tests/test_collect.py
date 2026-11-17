import asyncio
import json
from datetime import UTC, datetime

import pytest

from connector_telegram import collect
from connector_telegram.chats import Chat
from hex_common.watchlist import Term

CHAT = Chat("channel--00000000-0000-4000-8000-000000000001", "test group", "testgroup")
TERMS = [Term("domain", "example.com")]
WHEN = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)


class Msg:
    """A Telethon message stand-in whose media and downloads blow up when touched."""

    def __init__(self, id, text):
        self.id, self.message, self.date = id, text, WHEN

    @property
    def media(self):
        raise AssertionError("message media was read")

    def download_media(self, *a, **k):
        raise AssertionError("message media was downloaded")


class FakeTelegram:
    def __init__(self, messages):
        self.messages, self.calls = messages, []

    async def iter_messages(self, ref, limit=None, min_id=0):
        self.calls.append({"ref": ref, "limit": limit, "min_id": min_id})
        for m in sorted(self.messages, key=lambda m: -m.id)[:limit]:
            if m.id > min_id:
                yield m

    async def download_media(self, *a, **k):
        raise AssertionError("client download reached")


def run_poll(tg, state, sent):
    return asyncio.run(collect.poll(collect.TextOnly(tg), [CHAT], TERMS, state, sent.append, 50))


def test_text_only_wrapper_refuses_every_download():
    client = collect.TextOnly(FakeTelegram([]))
    for name in ("download_media", "download_file", "iter_download", "download_profile_photo"):
        with pytest.raises(PermissionError):
            getattr(client, name)
    assert client.iter_messages  # everything else passes through


def test_poll_reads_text_never_media():
    tg = FakeTelegram([Msg(1, "leak at example.com"), Msg(2, None), Msg(3, "hello")])
    sent, state = [], {}
    assert run_poll(tg, state, sent) == 1
    objects = json.loads(sent[0])["objects"]
    (report,) = [o for o in objects if o["type"] == "report"]
    assert report["description"].startswith("leak at example.com")
    assert report["object_refs"] == [CHAT.channel_id]
    assert report["external_references"][0]["url"] == "https://t.me/testgroup/1"
    assert state == {"testgroup": 3}  # a media-only message still moves the state on


def test_second_poll_asks_only_for_newer_and_sends_nothing_again():
    tg = FakeTelegram([Msg(1, "leak at example.com")])
    sent, state = [], {}
    run_poll(tg, state, sent)
    assert tg.calls[0] == {"ref": "testgroup", "limit": 50, "min_id": 0}
    assert run_poll(tg, state, sent) == 0
    assert tg.calls[1]["min_id"] == 1 and len(sent) == 1


def test_same_message_maps_to_the_same_report_id():
    ids = []
    for _ in range(2):
        sent = []
        run_poll(FakeTelegram([Msg(7, "example.com")]), {}, sent)
        ids += [o["id"] for o in json.loads(sent[0])["objects"] if o["type"] == "report"]
    assert ids[0] == ids[1]


def test_failing_chat_keeps_its_state_and_others_go_on():
    class Broken(FakeTelegram):
        async def iter_messages(self, ref, **kw):
            if ref == "broken":
                raise ValueError("not a member")
                yield
            async for m in super().iter_messages(ref, **kw):
                yield m

    other = Chat("channel--00000000-0000-4000-8000-000000000002", "broken", "broken")
    state, sent = {"broken": 5}, []
    tg = collect.TextOnly(Broken([Msg(1, "example.com")]))
    assert asyncio.run(collect.poll(tg, [other, CHAT], TERMS, state, sent.append, 50)) == 1
    assert state == {"broken": 5, "testgroup": 1}


def test_state_file_round_trip(tmp_path):
    path = tmp_path / "state.json"
    assert collect.load_state(path) == {}
    collect.save_state(path, {"testgroup": 9})
    assert collect.load_state(path) == {"testgroup": 9}


def test_renaming_the_channel_keeps_the_report_id():
    from connector_telegram import stix

    renamed = Chat(CHAT.channel_id, "a new name", CHAT.ref)
    ids = {stix.report(c, 7, "2026-11-17T09:00:00Z", "x", TERMS).id for c in (CHAT, renamed)}
    assert len(ids) == 1


def test_hit_carries_the_cves_and_countries_it_names():
    from connector_telegram.countries import Country

    syria = Country("location--00000000-0000-4000-8000-000000000002", ("Syria",))
    sent = []
    tg = collect.TextOnly(FakeTelegram([Msg(1, "example.com: CVE-2026-41940 used in Syria")]))
    asyncio.run(collect.poll(tg, [CHAT], TERMS, {}, sent.append, 50, [syria]))
    objects = json.loads(sent[0])["objects"]
    (vuln,) = [o for o in objects if o["type"] == "vulnerability"]
    (report,) = [o for o in objects if o["type"] == "report"]
    assert vuln["name"] == "CVE-2026-41940"
    assert report["object_refs"] == [CHAT.channel_id, syria.id, vuln["id"]]
