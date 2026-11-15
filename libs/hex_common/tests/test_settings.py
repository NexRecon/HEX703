import pytest

from hex_common import settings
from hex_common.settings import SettingsError


def test_get_returns_env_value(monkeypatch):
    monkeypatch.setenv("HEX_URL", "http://localhost:8080")
    assert settings.get("HEX_URL") == "http://localhost:8080"


def test_get_missing_without_default_names_the_variable(monkeypatch):
    monkeypatch.delenv("HEX_URL", raising=False)
    with pytest.raises(SettingsError, match="HEX_URL"):
        settings.get("HEX_URL")


def test_get_missing_uses_default(monkeypatch):
    monkeypatch.delenv("HEX_URL", raising=False)
    assert settings.get("HEX_URL", "fallback") == "fallback"


def test_get_int_and_bool(monkeypatch):
    monkeypatch.setenv("HEX_N", "30")
    monkeypatch.setenv("HEX_ON", "Yes")
    assert settings.get_int("HEX_N") == 30
    assert settings.get_bool("HEX_ON") is True
    assert settings.get_bool("HEX_OFF_UNSET", False) is False


@pytest.mark.parametrize(("getter", "value"), [("get_int", "thirty"), ("get_bool", "maybe")])
def test_bad_typed_value_is_a_clear_error(monkeypatch, getter, value):
    monkeypatch.setenv("HEX_X", value)
    with pytest.raises(SettingsError, match="HEX_X"):
        getattr(settings, getter)("HEX_X")


@pytest.mark.parametrize("value", ["CHANGE_ME_opencti_url", "  CHANGE_ME_opencti_url"])
def test_placeholder_env_value_refuses(monkeypatch, value):
    monkeypatch.setenv("HEX_URL", value)
    with pytest.raises(SettingsError, match="placeholder"):
        settings.get("HEX_URL")


def test_secret_read_from_file(monkeypatch, tmp_path):
    f = tmp_path / "leakradar_api_key"
    f.write_text("s3cr3t-value\n")
    monkeypatch.setenv("LEAKRADAR_API_KEY_FILE", str(f))
    assert settings.secret("LEAKRADAR_API_KEY") == "s3cr3t-value"


def test_secret_placeholder_refuses_without_leaking(monkeypatch, tmp_path):
    f = tmp_path / "k"
    f.write_text("CHANGE_ME_leakradar_api_key\n")
    monkeypatch.setenv("LEAKRADAR_API_KEY_FILE", str(f))
    with pytest.raises(SettingsError, match="placeholder") as err:
        settings.secret("LEAKRADAR_API_KEY")
    assert str(f) in str(err.value)


@pytest.mark.parametrize("content", [None, "", "  \n"])
def test_secret_missing_or_empty_file_is_a_clear_error(monkeypatch, tmp_path, content):
    f = tmp_path / "k"
    if content is not None:
        f.write_text(content)
    monkeypatch.setenv("TOKEN_FILE", str(f))
    with pytest.raises(SettingsError, match="TOKEN"):
        settings.secret("TOKEN")


def test_secret_ignores_plain_env_value(monkeypatch):
    monkeypatch.setenv("TOKEN", "in-env-not-allowed")
    monkeypatch.delenv("TOKEN_FILE", raising=False)
    with pytest.raises(SettingsError, match="TOKEN_FILE"):
        settings.secret("TOKEN")


def test_secret_error_never_contains_the_value(monkeypatch, tmp_path):
    f = tmp_path / "k"
    f.write_text("CHANGE_ME but-also-real-looking-value")
    monkeypatch.setenv("TOKEN_FILE", str(f))
    with pytest.raises(SettingsError) as err:
        settings.secret("TOKEN")
    assert "real-looking" not in str(err.value)
