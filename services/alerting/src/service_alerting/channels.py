"""Who gets an alert: named channels from deploy/alerts/alert-channels.env.

The file is read at start from ALERT_CHANNELS_FILE (compose mounts its folder; the settings
page edits it, #117, and a restart applies it); without that setting, from the environment.

A watchlist term labelled `alert:<name>` (in OpenCTI, D9) sends its alerts to channel <name>.
Each channel is one setting listing its destinations:

    ALERT_CHANNEL_OWNER=telegram:123456789
    ALERT_CHANNEL_SOC=telegram:-1001234567890,email:soc@example.org

Destination kinds: telegram, slack, email, log. send.py delivers telegram and log (#17);
slack and email are sent since #106 (send.py).
"""

import os
import re
from pathlib import Path

KINDS = {"telegram", "slack", "email", "log"}
_PREFIX = "ALERT_CHANNEL_"


class ChannelError(ValueError):
    """A channel setting that cannot be used; the service must not start with it."""


def lines(text: str) -> dict[str, str]:
    """KEY=value lines of an env file; comments and blank lines skipped."""
    out = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            out[key.strip()] = value.strip()
    return out


def read(environ=os.environ) -> dict[str, list[tuple[str, str]]]:
    """channel name (lower case) -> [(kind, address)]."""
    path = environ.get("ALERT_CHANNELS_FILE")
    if path:
        try:
            environ = lines(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:  # not made yet: no channels, as before (#117)
            environ = {}
        except OSError as e:
            raise ChannelError(f"ALERT_CHANNELS_FILE: cannot read {path} ({e.strerror})") from None
    channels = {}
    for key, raw in environ.items():
        if not key.startswith(_PREFIX):
            continue
        name = key[len(_PREFIX) :].lower()
        if not re.fullmatch(r"[a-z0-9_]+", name):
            raise ChannelError(f"{key}: channel names are letters, digits and _")
        dests = []
        for item in filter(None, (x.strip() for x in raw.split(","))):
            kind, _, address = item.partition(":")
            if kind not in KINDS or not address.strip():
                raise ChannelError(f"{key}: '{item}' is not one of {sorted(KINDS)}:<address>")
            dests.append((kind, address.strip()))
        if dests:
            channels[name] = dests
    return channels
