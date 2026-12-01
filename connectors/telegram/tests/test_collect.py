import asyncio
import json
from datetime import UTC, datetime

import pytest
import stix2
from telethon.errors import ChannelInvalidError, ChannelPrivateError, InvalidDCError
from telethon.tl.types import Channel, InputPeerChannel, User, Username

from connector_telegram import collect
from connector_telegram.chats import Chat
from hex_common.watchlist import Term

CHAT = Chat("channel--00000000-0000-4000-8000-000000000001", "test group", "testgroup")
OTHER = Chat("channel--00000000-0000-4000-8000-000000000002", "other group", "other")
A, B = 1000000001, 1000000002  # Telegram's ids; as the state file writes them:
KEY_A, KEY_B = f"-100{A}", f"-100{B}"
TERMS = [Term("domain", "example.com")]
WHEN = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)


class Msg:
    """A Telethon message stand-in whose media and downloads blow up when touched."""

    def __init__(self, id, text, chat=None):
        self.id, self.message, self.date, self.chat = id, text, WHEN, chat

    @property
    def media(self):
        raise AssertionError("message media was read")

    def download_media(self, *a, **k):
        raise AssertionError("message media was downloaded")


class FakeTelegram:
    """Every name is chat A with these messages, unless `names` maps it to another chat id."""

    def __init__(self, messages, names=None):
        self.messages, self.calls, self.names, self.resolved = messages, [], names or {}, []

    async def get_input_entity(self, ref):
        assert isinstance(ref, int)  # a username here would come from the session's memory
        return InputPeerChannel(self.names.get(ref, A), 99)

    async def get_entity(self, ref):
        self.resolved.append(ref)
        return Channel(self.names.get(ref, A), "x", None, WHEN, access_hash=99)

    async def iter_messages(self, peer, limit=None, min_id=0, ids=None):
        self.calls.append({"chat": peer.channel_id, "limit": limit, "min_id": min_id, "ids": ids})
        if ids is not None:
            for i in ids:
                yield next((m for m in self.messages if m.id == i), None)
            return
        for m in sorted(self.messages, key=lambda m: -m.id)[:limit]:
            if m.id > min_id:
                yield m

    async def download_media(self, *a, **k):
        raise AssertionError("client download reached")


def new_state(positions=(), **more):
    problems = {"read": {}, "store": {}}
    return {"positions": dict(positions), "peers": {}, "refused": {}, "problems": problems} | more


def sent_objects(sent, kind):
    return [o for b in sent for o in json.loads(b)["objects"] if o["type"] == kind]


def reports(sent):
    return sent_objects(sent, "report")


def notes(sent):
    return sent_objects(sent, "note")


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
    sent, state = [], new_state()
    assert run_poll(tg, state, sent) == 1
    objects = json.loads(sent[0])["objects"]
    (report,) = [o for o in objects if o["type"] == "report"]
    assert report["description"].startswith("leak at example.com")
    assert report["object_refs"] == [CHAT.channel_id]
    assert report["external_references"][0]["url"] == "https://t.me/testgroup/1"
    assert state["positions"] == {KEY_A: 3}  # a media-only message still moves the state on


def test_second_poll_asks_only_for_newer_and_sends_nothing_again():
    tg = FakeTelegram([Msg(1, "leak at example.com")])
    sent, state = [], new_state()
    run_poll(tg, state, sent)
    assert tg.calls[0] == {"chat": A, "limit": 50, "min_id": 0, "ids": None}
    assert run_poll(tg, state, sent) == 0
    assert tg.calls[1]["min_id"] == 1 and len(sent) == 1


def test_same_message_maps_to_the_same_report_id():
    ids = []
    for _ in range(2):
        sent = []
        run_poll(FakeTelegram([Msg(7, "example.com")]), new_state(), sent)
        ids += [o["id"] for o in json.loads(sent[0])["objects"] if o["type"] == "report"]
    assert ids[0] == ids[1]


class Broken(FakeTelegram):
    """Chat B cannot be read: `error` says why."""

    error = ChannelPrivateError(None)

    async def iter_messages(self, peer, **kw):
        if peer.channel_id == B:
            raise self.error
        async for m in super().iter_messages(peer, **kw):
            yield m


def poll_all(tg, state, send, chats=(OTHER, CHAT)):
    return asyncio.run(collect.poll(collect.TextOnly(tg), chats, TERMS, state, send, 50))


def test_failing_chat_keeps_its_state_and_others_go_on():
    state, sent = new_state({"other": 5}), []
    tg = Broken([Msg(1, "example.com")], {"other": B})
    assert poll_all(tg, state, sent.append) == 1
    assert state["positions"] == {"other": 5, KEY_A: 1}


def test_a_failing_import_does_not_stop_the_other_chats_or_messages(caplog):
    sent = []

    def send(bundle):
        if "t.me/other/1" in bundle:
            raise ValueError("import failed")
        sent.append(bundle)

    tg = FakeTelegram([Msg(1, "example.com"), Msg(2, "example.com")], {"other": B})
    state = new_state()
    assert poll_all(tg, state, send) == 3  # both of one chat, the second of the other
    assert state["refused"] == {KEY_B: [1]}
    assert "1 messages not taken by OpenCTI, e.g. 1" in caplog.text


def test_a_message_that_cannot_be_matched_does_not_hold_its_chat(monkeypatch):
    real = collect.match.hits

    def hits(text, terms):
        if text == "bad":
            raise ValueError("cannot be matched")
        return real(text, terms)

    monkeypatch.setattr(collect.match, "hits", hits)
    state, sent = new_state(), []
    assert run_poll(FakeTelegram([Msg(1, "bad"), Msg(2, "example.com")]), state, sent) == 1
    assert state["refused"] == {KEY_A: [1]} and len(reports(sent)) == 1


@pytest.mark.parametrize("outcome", ["rejected", "raises"])
def test_a_refused_message_is_retried_every_pass_until_taken(outcome):
    sent, ok = [], False

    def send(bundle):
        (report,) = reports([bundle])
        if report["name"].endswith("/1") and not ok:
            if outcome == "raises":
                raise ValueError("import failed")
            return [report["id"]]
        sent.append(bundle)
        return []

    state = new_state()
    tg = FakeTelegram([Msg(1, "example.com"), Msg(2, "example.com"), Msg(3, "nothing")])
    for _ in range(2):  # the newer hit is sent once, not again while the older one is refused
        poll_all(tg, state, send, [CHAT])
        assert state["positions"] == {KEY_A: 3} and state["refused"] == {KEY_A: [1]}
        assert [r["name"][-2:] for r in reports(sent)] == ["/2"]
    ok = True
    assert poll_all(tg, state, send, [CHAT]) == 1
    assert [r["name"][-2:] for r in reports(sent)] == ["/2", "/1"] and state["refused"] == {}
    tg.calls.clear()
    poll_all(tg, state, send, [CHAT])
    assert [c["ids"] for c in tg.calls] == [None]


def test_refused_messages_are_noted_on_the_channel():
    seen = []

    def send(bundle):
        seen.extend(notes([bundle]))
        return [r["id"] for r in reports([bundle])]

    tg, state = FakeTelegram([Msg(4, "example.com")]), new_state()
    for _ in range(4):
        poll_all(tg, state, send, [CHAT])
    (note,) = seen
    assert "OpenCTI does not take" in note["content"] and "e.g. 4." in note["content"]


def test_a_chat_lost_after_its_messages_were_refused_gets_its_own_note():
    seen = []

    def send(bundle):
        seen.extend(notes([bundle]))
        return [r["id"] for r in reports([bundle])]

    tg, state = Broken([Msg(4, "example.com")], {"other": B}), new_state()
    tg.names = {"other": A}
    for _ in range(3):
        poll_all(tg, state, send, [OTHER])
    state["peers"] = {"other": [B, 99]}  # banned from now on
    for _ in range(4):
        poll_all(tg, state, send, [OTHER])
    assert ["cannot read" in n["content"] for n in seen] == [False, True]
    assert state["problems"]["store"] and state["problems"]["read"]
    poll_all(tg, state, send, [])  # no longer listed
    assert state["problems"] == {"read": {}, "store": {}}


def test_refused_messages_cost_a_pass_three_imports_and_all_get_their_turn():
    tried = []

    def send(bundle):
        for r in reports([bundle]):
            tried.append(int(r["name"].rpartition("/")[2]))
            return [r["id"]]

    tg, state = FakeTelegram([Msg(i, "example.com") for i in range(1, 8)]), new_state()
    for expected in ([1, 2, 3], [4, 5, 6], [7, 1, 2], [3, 4, 5]):
        tried.clear()
        poll_all(tg, state, send, [CHAT])
        assert tried == expected and sorted(state["refused"][KEY_A]) == list(range(1, 8))
    tg.messages.append(Msg(8, "example.com"))
    tried.clear()
    poll_all(tg, state, send, [CHAT])
    assert tried == [8, 6, 7]  # a new message does not wait behind the refused ones
    assert poll_all(tg, state, lambda b: [], [CHAT]) == 8 and state["refused"] == {}


def test_more_refused_messages_than_one_request_returns_are_all_kept(monkeypatch):
    monkeypatch.setattr(collect, "RETRY_PER_PASS", 2)
    state = new_state({KEY_A: 9}, refused={KEY_A: [1, 2, 3]})
    tg = FakeTelegram([Msg(i, "example.com") for i in (1, 2, 3)])
    assert poll_all(tg, state, lambda b: [], [CHAT]) == 2 and state["refused"] == {KEY_A: [3]}


def test_the_note_names_a_few_of_many_refused_messages():
    seen = []

    def send(bundle):
        seen.extend(notes([bundle]))
        return [r["id"] for r in reports([bundle])]

    tg, state = FakeTelegram([Msg(i, "example.com") for i in range(1, 51)]), new_state()
    for _ in range(3):
        poll_all(tg, state, send, [CHAT])
    (note,) = seen
    assert "50 messages not taken by OpenCTI, e.g. 5, 6, 7, 8, 9." in note["content"]


def test_a_vulnerability_opencti_did_not_change_does_not_hold_its_report():
    def send(bundle):
        return [o["id"] for o in sent_objects([bundle], "vulnerability")]

    state, tg = new_state(), FakeTelegram([Msg(1, "example.com CVE-2026-41940")])
    assert poll_all(tg, state, send, [CHAT]) == 1 and state["refused"] == {}


def test_a_refused_message_deleted_meanwhile_is_let_go_with_a_warning(caplog):
    state = new_state({KEY_A: 9}, refused={KEY_A: [4]})
    poll_all(FakeTelegram([]), state, lambda b: [], [CHAT])
    assert state["refused"] == {} and "deleted before OpenCTI took them: [4]" in caplog.text


def test_a_lost_chat_is_noted_once_on_its_channel_after_three_passes():
    state, sent = new_state({"other": 5}), []
    tg = Broken([], {"other": B})
    for expected in (0, 0, 1, 1):
        poll_all(tg, state, sent.append)
        assert len(notes(sent)) == expected
    (note,) = notes(sent)
    assert note["object_refs"] == [OTHER.channel_id]
    assert "ChannelPrivateError" in note["content"] and "other group" in note["abstract"]
    assert note["labels"] == ["hex-alert", "sev:medium"]
    assert note["object_marking_refs"] == [stix2.TLP_AMBER.id]
    assert state["positions"]["other"] == 5
    poll_all(FakeTelegram([], {"other": B}), state, sent.append)  # readable again
    assert state["problems"] == {"read": {}, "store": {}}


def test_a_note_opencti_did_not_take_is_tried_again():
    state, seen = new_state(), []

    def send(bundle):
        seen.extend(notes([bundle]))
        return [seen[-1]["id"]] if len(seen) == 1 else []

    for _ in range(5):
        poll_all(Broken([], {"other": B}), state, send, [OTHER])
    assert len(seen) == 2 and seen[0]["id"] == seen[1]["id"]


def test_a_failing_note_import_does_not_stop_the_other_chats():
    def send(bundle):
        if notes([bundle]):
            raise ValueError("import failed")

    state, tg = new_state(), Broken([Msg(1, "example.com")], {"other": B})
    for _ in range(3):
        poll_all(tg, state, send)
    assert state["problems"]["read"][OTHER.channel_id]["noted"] is False


def test_telegram_being_down_is_not_a_lost_chat_and_its_count_goes_on():
    state, sent, tg = new_state(), [], Broken([], {"other": B})
    for _ in range(2):  # two passes it really fails
        poll_all(tg, state, sent.append)
    lost = tg.error
    for tg.error in (ConnectionError(), TimeoutError(), InvalidDCError(None, "")):
        for _ in range(4):
            poll_all(tg, state, sent.append)
    assert notes(sent) == [] and state["problems"]["read"][OTHER.channel_id]["passes"] == 2
    tg.error = lost
    poll_all(tg, state, sent.append)
    assert len(notes(sent)) == 1


def test_a_name_that_is_a_person_is_not_read(caplog):
    class Person(FakeTelegram):
        async def get_entity(self, ref):
            return User(A, access_hash=99)

    tg, state = Person([Msg(1, "example.com")]), new_state()
    assert run_poll(tg, state, []) == 0 and tg.calls == [] and state["problems"]["read"]
    assert "not a group or channel" in caplog.text


def test_old_state_file_moves_to_chat_ids_without_rereading(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"testgroup": 41, KEY_B: 7, "gone": 3}))
    private = Chat(OTHER.channel_id, "private", int(KEY_B))
    tg = FakeTelegram([Msg(41, "example.com")], {int(KEY_B): B})
    state, sent = collect.load_state(path), []
    assert poll_all(tg, state, sent.append, [CHAT, private]) == 1  # 41 is new to the private one
    assert [(c["chat"], c["min_id"], c["limit"]) for c in tg.calls] == [(A, 41, None), (B, 7, None)]
    assert state["positions"] == {KEY_A: 41, KEY_B: 41, "gone": 3}


def test_old_position_under_both_name_and_id_keeps_the_newer():
    state, tg = new_state({"testgroup": 41, KEY_A: 30}), FakeTelegram([])
    run_poll(tg, state, [])
    assert tg.calls[0]["min_id"] == 41 and state["positions"] == {KEY_A: 41}


def test_old_state_file_with_a_chat_named_like_a_new_key(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"positions": 41}')
    assert collect.load_state(path)["positions"] == {"positions": 41}


def test_state_file_round_trip(tmp_path):
    path = tmp_path / "state.json"
    assert collect.load_state(path) == new_state()
    state = new_state({KEY_A: 9}, peers={"testgroup": [A, 2**63 - 1]})
    collect.save_state(path, state)
    assert collect.load_state(path) == state


def test_a_save_cut_short_keeps_the_old_state(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    collect.save_state(path, new_state({KEY_A: 9}))

    def half(self, text):
        with self.open("w") as f:
            f.write(text[:5])
        raise OSError("disk full")

    monkeypatch.setattr(type(path), "write_text", half)
    with pytest.raises(OSError):
        collect.save_state(path, new_state({KEY_A: 10}))
    assert collect.load_state(path) == new_state({KEY_A: 9})


def test_renamed_chat_is_still_read_and_the_link_follows(caplog):
    state, sent = new_state({"testgroup": 1}), []
    run_poll(FakeTelegram([]), state, sent)
    now = Channel(A, "x", None, WHEN, usernames=[
        Username("Not_Shown", active=False), Username("New_Name", active=True)])  # fmt: skip
    tg = FakeTelegram([Msg(2, "example.com", now)], {"testgroup": B})  # the name is another's
    assert run_poll(tg, state, sent) == 1
    assert tg.calls[0]["chat"] == A and tg.resolved == []
    (report,) = reports(sent)
    assert report["name"] == "Telegram https://t.me/testgroup/2"  # what its id comes from
    assert report["external_references"][0]["url"] == "https://t.me/new_name/2"
    assert "@testgroup is now new_name" in caplog.text


@pytest.mark.parametrize(
    ("username", "link"),
    [(None, f"https://t.me/c/{A}/2"), ("TestGroup", "https://t.me/testgroup/2")],
)
def test_link_of_a_chat_without_a_public_name_and_of_one_not_renamed(username, link):
    sent, chat = [], Channel(A, "x", None, WHEN, username=username)
    run_poll(FakeTelegram([Msg(2, "example.com", chat)]), new_state(), sent)
    assert reports(sent)[0]["external_references"][0]["url"] == link


def test_a_chat_listed_by_id_is_never_renamed(caplog):
    chat = Channel(A, "x", None, WHEN, username="public")
    sent, listed = [], Chat(CHAT.channel_id, "by id", int(KEY_A))
    poll_all(FakeTelegram([Msg(2, "example.com", chat)]), new_state(), sent.append, [listed])
    assert reports(sent)[0]["external_references"][0]["url"] == f"https://t.me/c/{A}/2"
    assert "update the Channel" not in caplog.text


def test_hits_are_sent_oldest_first():
    sent = []
    run_poll(FakeTelegram([Msg(i, "example.com") for i in (2, 3, 1)]), new_state(), sent)
    assert [r["name"][-2:] for r in reports(sent)] == ["/1", "/2", "/3"]


def test_listing_the_new_name_goes_on_where_the_old_one_stopped():
    state, sent = new_state(), []
    tg = FakeTelegram([Msg(1, "example.com")])
    run_poll(tg, state, sent)
    poll_all(tg, state, sent.append, [Chat(CHAT.channel_id, CHAT.name, "newname")])
    assert tg.calls[-1]["min_id"] == 1 and len(reports(sent)) == 1
    assert state["peers"] == {"newname": [A, 99]}


class NewLogin(FakeTelegram):
    """Refuses any access hash but its own, as Telegram does after a login as another account."""

    async def iter_messages(self, peer, **kw):
        if peer.access_hash != 99:
            raise ChannelInvalidError(None)
        async for m in super().iter_messages(peer, **kw):
            yield m


def test_a_new_login_finds_the_chat_again():
    state = new_state({KEY_A: 1}, peers={"testgroup": [A, 55]})
    assert run_poll(NewLogin([Msg(2, "example.com")]), state, []) == 1
    assert state["peers"] == {"testgroup": [A, 99]} and state["positions"] == {KEY_A: 2}


def test_another_chat_under_the_old_name_is_not_read(caplog):
    state = new_state({KEY_A: 1}, peers={"testgroup": [A, 55]})
    tg = NewLogin([Msg(2, "example.com")], {"testgroup": B})
    assert run_poll(tg, state, []) == 0
    assert state["positions"] == {KEY_A: 1} and "belongs to another chat" in caplog.text
    poll_all(tg, state, lambda b: [], [])  # taken off the list, then listed again: it is meant
    assert run_poll(tg, state, []) == 1 and state["positions"] == {KEY_A: 1, KEY_B: 2}


def test_renaming_the_channel_keeps_the_report_id():
    from connector_telegram import stix

    renamed = Chat(CHAT.channel_id, "a new name", CHAT.ref)
    ids = {stix.report(c, 7, "2026-11-17T09:00:00Z", "x", TERMS).id for c in (CHAT, renamed)}
    assert len(ids) == 1


def test_hit_carries_the_cves_and_countries_it_names():
    from hex_common.countries import Country

    syria = Country("location--00000000-0000-4000-8000-000000000002", ("Syria",))
    sent = []
    tg = collect.TextOnly(FakeTelegram([Msg(1, "example.com: CVE-2026-41940 used in Syria")]))
    asyncio.run(collect.poll(tg, [CHAT], TERMS, new_state(), sent.append, 50, [syria]))
    objects = json.loads(sent[0])["objects"]
    (vuln,) = [o for o in objects if o["type"] == "vulnerability"]
    (report,) = [o for o in objects if o["type"] == "report"]
    assert vuln["name"] == "CVE-2026-41940"
    assert report["object_refs"] == [CHAT.channel_id, syria.id, vuln["id"]]
