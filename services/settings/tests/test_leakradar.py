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
    s = Session(body={})
    leakradar.set_active(KEY, "14914", True, session=s)
    ((method, url, kw),) = s.calls
    assert (method, url) == ("PATCH", "https://api.leakradar.io/notifications/14914/active")
    assert kw["json"] == {"is_active": True} and kw["allow_redirects"] is False
    assert kw["headers"]["Authorization"] == f"Bearer {KEY}"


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
