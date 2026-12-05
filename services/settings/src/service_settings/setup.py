"""The Setup tab's actions (#117), for OpenCTI admins only, and nothing more: who gets alerts
(deploy/alerts/alert-channels.env), the alert bot's token (replaced, never read back to the
page), a test message, and a restart of alerting or monitor through a Docker API proxy that
allows those two restarts only (deploy/restart-proxy.cfg). .env, other secrets and other
containers cannot be reached from here.
"""

import os
import re
import threading
from pathlib import Path

import requests

from hex_common.settings import PLACEHOLDER_PREFIX
from service_alerting import channels, send
from service_settings.rules import FormError

PREFIX = "ALERT_CHANNEL_"
NAME = re.compile(r"[a-z0-9_]{1,32}")
# per kind, the addresses the page accepts: no comma, "=", space or line break can get through
ADDRESS = {
    "telegram": re.compile(r"-?[0-9]{1,20}"),  # chat id
    "log": re.compile(r"[A-Za-z0-9_.-]{1,64}"),
    "email": re.compile(r"[A-Za-z0-9_.+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}"),
    "slack": re.compile(r"[A-Za-z0-9#_.-]{1,80}"),
}
HEADER = "# Who gets alerts (services/alerting); edited in the settings page's Setup tab (#117).\n"
LOCK = threading.Lock()  # one write at a time: the page serves requests in threads
BOT = re.compile(r"[0-9]{5,15}:[A-Za-z0-9_-]{30,60}")  # Telegram's bot token shape


def configured(path: str) -> dict[str, str]:
    """channel name -> its destinations as one line, as alerting reads the file."""
    return {n: ",".join(f"{k}:{a}" for k, a in d)
            for n, d in channels.read({"ALERT_CHANNELS_FILE": path}).items()}  # fmt: skip


def channel_name(raw: str) -> str:
    name = raw.strip().lower()
    if not NAME.fullmatch(name):
        raise FormError("settings.setup.error.name")
    return name


def destinations(raw: str) -> str:
    """'telegram:-100123, log:owner' -> the same, checked and tidied."""
    out = []
    for item in filter(None, (x.strip() for x in raw.split(","))):
        kind, _, address = item.partition(":")
        kind, address = kind.strip().lower(), address.strip()
        if kind not in ADDRESS or not ADDRESS[kind].fullmatch(address):
            raise FormError("settings.setup.error.destination")
        out.append(f"{kind}:{address}")
    if not out:
        raise FormError("settings.setup.error.destination")
    return ",".join(out)


def set_channel(text: str, name: str, value: str | None) -> str:
    """The file's text with channel `name` set to `value` (None: removed). Comments and other
    lines stay as they are."""
    key, out, done = f"{PREFIX}{name.upper()}", [], False
    for line in text.splitlines():
        if line.strip().partition("=")[0].strip() == key:
            if value is not None and not done:
                out.append(f"{key}={value}")
            done = True
        else:
            out.append(line)
    if value is not None and not done:
        out.append(f"{key}={value}")
    return "\n".join(out) + "\n"


def write_in_place(path: str, text: str) -> None:
    """Rewritten in place, not replaced: the file keeps its owner and mode (600 for the token),
    and a container that mounts the single file (compose secrets) sees the new content. A file
    not made yet is created 600."""
    with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), "r+", encoding="utf-8") as f:
        f.write(text)  # over the old text first, then cut what is left: never an empty file (#198)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())


def save_channel(path: str, name: str, value: str | None) -> None:
    with LOCK:  # read, change, write as one step: two admins saving at once both count
        _save_channel(path, name, value)


def _save_channel(path: str, name: str, value: str | None) -> None:
    try:
        old = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        old = HEADER
    new = set_channel(old, name, value)
    channels.read(channels.lines(new))  # the whole file must still read as alerting reads it
    write_in_place(path, new)


def bot_is_set(path: str) -> bool:
    try:
        value = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return bool(value) and not value.startswith(PLACEHOLDER_PREFIX)


def replace_bot(path: str, value: str) -> None:
    value = value.strip()
    if not BOT.fullmatch(value):
        raise FormError("settings.setup.error.bot")
    with LOCK:
        write_in_place(path, value + "\n")


def send_test(channels_path: str, bot_path: str, lang: str) -> tuple[int, list]:
    """A test message to every destination, as alerting sends it -> (destinations, the failed
    sends as (kind, address, language, why)). Telegram uses the bot file this tab edits; Slack
    and e-mail use alerting's own senders and the files compose mounts here (#278)."""
    known = channels.read({"ALERT_CHANNELS_FILE": channels_path})
    by_kind = send.senders({n: [d for d in ds if d[0] != "telegram"] for n, ds in known.items()})
    if any(kind == "telegram" for dests in known.values() for kind, _ in dests):
        if not bot_is_set(bot_path):
            raise FormError("settings.setup.error.no_bot")
        by_kind["telegram"] = send.telegram(Path(bot_path).read_text(encoding="utf-8").strip())
    results: list = []
    send.test(known, by_kind, send.languages(lang), results)
    return sum(len(d) for d in known.values()), [r for r in results if r[3] is not None]


def restart(url: str, container: str, session=requests) -> None:
    """Docker restarts the container (stop, then start: its files are read again)."""
    r = session.post(f"{url}/containers/{container}/restart", params={"t": 10}, timeout=60)
    if r.status_code != 204:
        raise FormError("settings.setup.error.restart")
