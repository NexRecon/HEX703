"""Typed settings from the environment; secrets from one file each (D11)."""

import os
from pathlib import Path

# deploy/secrets/* and .env.example start every placeholder with this (docs/SECRETS.md).
PLACEHOLDER_PREFIX = "CHANGE_ME"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class SettingsError(Exception):
    """A setting or secret is missing or invalid; the service must not start."""


def _check(name: str, value: str) -> str:
    if value.strip().startswith(PLACEHOLDER_PREFIX):
        raise SettingsError(f"{name} is still a placeholder; fill it in before starting")
    return value


def get(name: str, default: str | None = None) -> str:
    value = os.environ.get(name)
    if value is None:
        if default is None:
            raise SettingsError(f"{name} is not set")
        return default
    return _check(name, value)


def get_int(name: str, default: int | None = None) -> int:
    raw = get(name, None if default is None else str(default))
    try:
        return int(raw)
    except ValueError:
        raise SettingsError(f"{name} must be an integer, got {raw!r}") from None


def get_bool(name: str, default: bool | None = None) -> bool:
    raw = get(name, None if default is None else str(default)).strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise SettingsError(f"{name} must be true/false, got {raw!r}")


def secret(name: str) -> str:
    """Read the secret from the file named by <name>_FILE. Errors never include the value."""
    path = os.environ.get(f"{name}_FILE")
    if not path:
        raise SettingsError(f"{name}_FILE is not set (see docs/SECRETS.md)")
    try:
        value = Path(path).read_text(encoding="utf-8").strip()
    except OSError as e:
        raise SettingsError(f"{name}: cannot read {path} ({e.strerror})") from None
    if not value:
        raise SettingsError(f"{name}: {path} is empty")
    if value.startswith(PLACEHOLDER_PREFIX):
        raise SettingsError(f"{name}: {path} is still a placeholder; fill it in before starting")
    return value
