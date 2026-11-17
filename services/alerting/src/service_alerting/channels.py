"""Who gets an alert: named channels from the environment (deploy/alert-channels.env).

A watchlist term labelled `alert:<name>` (in OpenCTI, D9) sends its alerts to channel <name>.
Each channel is one setting listing its destinations:

    ALERT_CHANNEL_OWNER=telegram:123456789
    ALERT_CHANNEL_SOC=telegram:-1001234567890,email:soc@example.org

Destination kinds: telegram, slack, email, log. send.py delivers telegram and log (#17);
slack and email are logged until #106.
"""

import os
import re

KINDS = {"telegram", "slack", "email", "log"}
_PREFIX = "ALERT_CHANNEL_"


class ChannelError(ValueError):
    """A channel setting that cannot be used; the service must not start with it."""


def read(environ=os.environ) -> dict[str, list[tuple[str, str]]]:
    """channel name (lower case) -> [(kind, address)]."""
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
