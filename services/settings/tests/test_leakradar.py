import os
import stat

import pytest
import requests

from service_settings import leakradar
from service_settings.rules import FormError

KEY = "lr_test_key_not_real_0123456789abcdef"


class Session:
    """Stands in for requests: records each call, answers with a status and JSON."""

    def __init__(self, status=200, body=None, error=None):
        self.status, self.body, self.error, self.calls = status, body, error, []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if self.error:
            raise self.error

        class R:
            status_code = self.status

            def json(_):
                return self.body

        return R()


def test_monitor_switch_is_a_patch_of_active_only():
    s = Session(body=[{"id": 14914, "auto_unlock": False}])
    leakradar.set_active(KEY, "14914", True, session=s)
    (get, (method, url, kw)) = s.calls
    assert get[:2] == ("GET", "https://api.leakradar.io/notifications")
    assert (method, url) == ("PATCH", "https://api.leakradar.io/notifications/14914/active")
    assert kw["json"] == {"is_active": True} and kw["allow_redirects"] is False
    assert kw["headers"]["Authorization"] == f"Bearer {KEY}"


def test_a_monitor_that_unlocks_by_itself_cannot_be_switched_on():
    s = Session(body=[{"id": 14914, "auto_unlock": True}])
    with pytest.raises(FormError, match="auto_unlock"):  # it would spend outside the daily cap
        leakradar.set_active(KEY, "14914", True, session=s)
    assert [c[0] for c in s.calls] == ["GET"]  # no PATCH
    leakradar.set_active(KEY, "14914", False, session=s)  # switching off is always allowed
    assert [c[0] for c in s.calls] == ["GET", "PATCH"]


@pytest.mark.parametrize("bad", ["14914/../unlock", "1 2", "", chr(0x661) + chr(0x662)])
def test_monitor_id_must_be_plain_digits(bad):
    s = Session(body={})
    with pytest.raises(FormError):
        leakradar.set_active(KEY, bad, False, session=s)
    assert s.calls == []


def test_points_add_plan_and_bought_points():
    s = Session(body={"subscription_points": 900, "extra_points": None})
    assert leakradar.points(KEY, session=s) == 900
    assert s.calls[0][:2] == ("GET", "https://api.leakradar.io/profile")


def test_errors_never_carry_the_key_or_the_body():
    with pytest.raises(leakradar.LeakRadarError) as e:
        leakradar.monitors(KEY, session=Session(status=401, body={"detail": "secret"}))
    assert "401" in str(e.value) and KEY not in str(e.value) and "secret" not in str(e.value)
    with pytest.raises(leakradar.LeakRadarError) as e:
        leakradar.monitors(KEY, session=Session(error=requests.ConnectionError(KEY)))
    assert KEY not in str(e.value)


def test_a_redirect_is_an_error_not_followed():
    with pytest.raises(leakradar.LeakRadarError):
        leakradar.monitors(KEY, session=Session(status=302))


def test_key_is_read_only_when_set_and_replaced_in_place(tmp_path):
    f = tmp_path / "leakradar_token"
    assert leakradar.read_key(str(f)) == ""
    f.write_text("CHANGE_ME\n")
    os.chmod(f, 0o600)
    assert leakradar.read_key(str(f)) == ""
    leakradar.replace_key(str(f), f"  {KEY}\n")
    assert f.read_text() == KEY + "\n" and leakradar.read_key(str(f)) == KEY
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    for bad in ["short", KEY + " extra", KEY + "\nX=1"]:
        with pytest.raises(FormError):
            leakradar.replace_key(str(f), bad)
    assert f.read_text() == KEY + "\n"


@pytest.mark.parametrize("body", [{"items": []}, ["not a monitor"], "x"])
def test_an_unexpected_monitor_list_is_a_leakradar_error(body):
    with pytest.raises(leakradar.LeakRadarError):
        leakradar.monitors(KEY, session=Session(body=body))


def test_a_reply_that_is_not_json_is_a_leakradar_error():
    class Broken(Session):
        def request(self, method, url, **kw):
            r = super().request(method, url, **kw)
            r.json = lambda: (_ for _ in ()).throw(ValueError("not json"))
            return r

    with pytest.raises(leakradar.LeakRadarError):
        leakradar.points(KEY, session=Broken())
    with pytest.raises(leakradar.LeakRadarError):
        leakradar.points(KEY, session=Session(body={"subscription_points": "lots"}))


def test_no_switch_without_a_key():
    s = Session(body={})
    with pytest.raises(FormError):
        leakradar.set_active("", "14914", True, session=s)
    assert s.calls == []


class Calls(Session):
    """Answers each call in turn from `answers`: (status, body)."""

    def __init__(self, *answers):
        super().__init__()
        self.answers = list(answers)

    def request(self, method, url, **kw):
        self.status, self.body = self.answers.pop(0)
        return super().request(method, url, **kw)


def test_dark_web_watch_is_a_dark_web_monitor_that_never_auto_unlocks():
    s = Calls((200, [{"id": 5, "type": "email"}, {"id": 6}]), (201, {"id": 99}))
    leakradar.add_dark_web_watch(KEY, "  corp example ", session=s)
    (m1, u1, _), (m2, u2, kw) = s.calls
    assert (m1, u1) == ("GET", "https://api.leakradar.io/notification_methods")
    assert (m2, u2) == ("POST", "https://api.leakradar.io/notifications")
    assert kw["json"] == {"type": "dark_web", "method_id": 5,
                          "filters": {"query": "corp example"}, "auto_unlock": False}  # fmt: skip


@pytest.mark.parametrize("term", ["x", "a" * 255, "corp\nexample", "   "])
def test_a_bad_watch_term_calls_nothing(term):
    s = Calls()
    with pytest.raises(FormError):
        leakradar.add_dark_web_watch(KEY, term, session=s)
    assert s.calls == []


def test_watch_needs_a_channel_and_an_already_watched_term_is_said_plainly():
    with pytest.raises(FormError, match="no_channel"):
        leakradar.add_dark_web_watch(KEY, "corp", session=Calls((200, [])))
    with pytest.raises(FormError, match="watched"):
        leakradar.add_dark_web_watch(KEY, "corp", session=Calls((200, [{"id": 5}]), (409, {})))
    with pytest.raises(FormError):
        leakradar.add_dark_web_watch("", "corp", session=Calls())


def test_a_post_is_read_by_its_id_fully_encoded_in_one_path_segment():
    s = Session(body={"id": "x", "content": "x"})
    assert leakradar.post(KEY, "forum:t/12.html?p=1%20", session=s)["content"] == "x"
    assert s.calls[0][:2] == (
        "GET",
        "https://api.leakradar.io/search/dark-web/post/forum%3At%2F12.html%3Fp%3D1%2520",
    )
    leakradar.post(KEY, "../profile", session=s)  # stays inside the post path
    assert s.calls[1][1].endswith("/search/dark-web/post/..%2Fprofile")  # fmt: skip
    for bad in ["", ".", "..", "a b", "a\nb", "x" * 513, chr(0x661)]:
        with pytest.raises(FormError):
            leakradar.post(KEY, bad, session=Session(body={}))
    with pytest.raises(leakradar.LeakRadarError):
        leakradar.post(KEY, "a", session=Session(body=["not a post"]))


def test_dark_web_search_builds_the_request_from_its_options():
    s = Session(body={"items": [], "total": 0})
    leakradar.dark_web_search(KEY, leakradar.Search("corp"), session=s)
    ((method, url, kw),) = s.calls
    assert method == "POST" and kw["json"] == {"query": "corp"}
    assert url == ("https://api.leakradar.io/search/dark-web?page=1&page_size=25"
                   "&sort_by=ingested_at&sort_order=desc")  # fmt: skip
    full = leakradar.Search("x y", "author", "2026-01-01", "2026-02-01", ("A", "B c"), "published")
    leakradar.dark_web_search(KEY, full, page=3, page_size=100, session=s)
    method, url, kw = s.calls[1]
    assert kw["json"] == {"author": "x y"}
    assert "page=3&page_size=100&sort_by=published_at" in url
    assert "date_from=2026-01-01T00%3A00%3A00Z&date_to=2026-02-01T23%3A59%3A59Z" in url
    assert url.endswith("&sources=A%2CB+c")
    with pytest.raises(leakradar.LeakRadarError):
        leakradar.dark_web_search(KEY, leakradar.Search("corp"), session=Session(body=["no"]))


BAD_FORMS = [
    {"q": ["x"]},
    {"q": ["a\nb"]},
    {"q": ["corp"], "field": ["body"]},
    {"q": ["corp"], "sort": ["oldest"]},
    {"q": ["corp"], "count": ["5000"]},
    {"q": ["corp"], "from": ["01/02/2026"]},
    {"q": ["corp"], "to": ["2026-13-99"]},
    {"q": ["corp"], "source": ["a,b"]},
    {"q": ["corp"], "source": ["x" * 101]},
    {"q": ["corp"], "source": [str(n) for n in range(21)]},
]


@pytest.mark.parametrize("form", BAD_FORMS)
def test_bad_search_options_are_refused_before_any_call(form):
    with pytest.raises(FormError):
        leakradar.search_from(form)


def test_search_options_from_a_form_and_how_many_a_save_takes():
    s = leakradar.search_from({"q": [" syria "], "source": ["A", "A", " B "], "count": ["all"]})
    assert s == leakradar.Search("syria", sources=("A", "B"), count="all")
    assert s.wanted(320) == 320 and s.wanted(5000) == leakradar.SAVE_CAP
    assert leakradar.Search("x", count="100").wanted(30) == 30


def test_the_forum_list():
    s = Session(body={"sources": [{"name": "Forum B", "count": 2}, {"name": "Cracked"}, {"x": 1}]})
    assert leakradar.dark_web_sources(KEY, session=s) == ["Cracked", "Forum B"]
