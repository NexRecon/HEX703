import json
from pathlib import Path

import pytest

from hex_common import i18n

REPO_LOCALES = Path(__file__).resolve().parents[3] / "locales"


@pytest.fixture
def locales(monkeypatch, tmp_path):
    (tmp_path / "en.json").write_text(json.dumps({"hello": "Hello {name}", "only.en": "English"}))
    (tmp_path / "ar.json").write_text(json.dumps({"hello": "AR {name}"}))
    monkeypatch.setenv("HEX_LOCALES_DIR", str(tmp_path))
    i18n.load.cache_clear()
    yield
    i18n.load.cache_clear()


def test_english_is_the_default(locales):
    assert i18n.t("hello", name="Ali") == "Hello Ali"


def test_arabic_when_asked(locales):
    assert i18n.t("hello", "ar", name="Ali") == "AR Ali"


def test_missing_arabic_key_falls_back_to_english(locales):
    assert i18n.t("only.en", "ar") == "English"


def test_unknown_language_falls_back_to_english(locales):
    assert i18n.t("hello", "fr", name="Ali") == "Hello Ali"


def test_key_missing_everywhere_raises(locales):
    with pytest.raises(KeyError, match="nope"):
        i18n.t("nope")


def test_repo_locales_have_the_same_keys():
    en = json.loads((REPO_LOCALES / "en.json").read_text(encoding="utf-8"))
    ar = json.loads((REPO_LOCALES / "ar.json").read_text(encoding="utf-8"))
    assert en, "locales/en.json is empty"
    assert set(en) - set(ar) == set(), "keys missing from ar.json"
    assert set(ar) - set(en) == set(), "keys missing from en.json"


def test_lang_cannot_reach_outside_locales(locales, tmp_path):
    (tmp_path.parent / "evil.json").write_text(json.dumps({"hello": "EVIL"}))
    assert i18n.t("hello", "../evil", name="Ali") == "Hello Ali"
