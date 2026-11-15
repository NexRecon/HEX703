"""User-facing text: t("key", lang) from locales/<lang>.json, English as the fallback."""

import json
from functools import cache
from pathlib import Path

from hex_common import settings

# libs/hex_common/src/hex_common/i18n.py -> repo root; containers set HEX_LOCALES_DIR.
_REPO_LOCALES = Path(__file__).resolve().parents[4] / "locales"
# Only these reach the file path, so a caller-supplied lang cannot point outside locales/.
LANGS = ("en", "ar")


@cache
def load(lang: str) -> dict[str, str]:
    path = Path(settings.get("HEX_LOCALES_DIR", str(_REPO_LOCALES))) / f"{lang}.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def t(key: str, lang: str = "en", **values: object) -> str:
    if lang not in LANGS:
        lang = "en"
    text = load(lang).get(key) or load("en").get(key)
    if text is None:
        raise KeyError(f"translation key {key!r} is missing from locales/en.json")
    return text.format(**values)
