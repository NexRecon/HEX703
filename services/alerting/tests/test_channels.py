import pytest

from service_alerting import channels


def test_channels_from_settings():
    env = {
        "ALERT_CHANNEL_OWNER": "telegram:123456789",
        "ALERT_CHANNEL_SOC": "telegram:-1001234567890, email:soc@example.org",
        "ALERT_CHANNEL_EMPTY": "",
        "OTHER": "x",
    }
    assert channels.read(env) == {
        "owner": [("telegram", "123456789")],
        "soc": [("telegram", "-1001234567890"), ("email", "soc@example.org")],
    }


@pytest.mark.parametrize("bad", ["sms:123", "telegram:", "telegram"])
def test_unknown_kind_or_missing_address_is_refused(bad):
    with pytest.raises(channels.ChannelError):
        channels.read({"ALERT_CHANNEL_SOC": bad})


def test_bad_channel_name_is_refused():
    with pytest.raises(channels.ChannelError):
        channels.read({"ALERT_CHANNEL_SO-C": "log:x"})
