"""Serve the settings page (#34). Setup: README.md.

uv run python -m service_settings   # http://127.0.0.1:8090
"""

import functools
import logging
import os
import re

import pycti

from hex_common import settings
from service_settings import web


def make_api(url: str, auth: str):
    """One client per signed-in user, with their Authorization value (Basic or Bearer, web.py).
    pycti needs a token argument; custom_headers replaces its Bearer header (applied last)."""
    if ";" in auth:  # pycti splits custom_headers on ";": no extra headers through a credential
        raise ValueError("credential contains ';'")
    return pycti.OpenCTIApiClient(url, "user-credentials", log_level="error",
                                  perform_health_check=False,
                                  custom_headers=f"Authorization:{auth}")  # fmt: skip


def channel_names(environ=os.environ) -> list[str]:
    """Channel names from ALERT_CHANNEL_<NAME> (deploy/alert-channels.env); addresses unused."""
    return sorted(
        k[len("ALERT_CHANNEL_") :].lower()
        for k, v in environ.items()
        if k.startswith("ALERT_CHANNEL_")
        and v.strip()
        and re.fullmatch(r"[a-z0-9_]+", k[len("ALERT_CHANNEL_") :].lower())
    )


def host_names(value: str) -> list[str]:
    names = [h.strip().lower() for h in value.split(",") if h.strip()]  # "": a request without Host
    if not names:
        raise settings.SettingsError("SETTINGS_HOSTS names no host")
    return names


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("api", "worker"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    url = settings.get("OPENCTI_URL", "http://127.0.0.1:8080")

    # Host names the page answers to (DNS rebinding guard); add one if it is reached by another
    hosts = host_names(settings.get("SETTINGS_HOSTS", "127.0.0.1,localhost"))
    setup = None
    if settings.get("ALERT_CHANNELS_FILE", ""):  # the Setup tab (#117): compose sets these
        project = settings.get("SETTINGS_PROJECT")
        setup = {"channels": settings.get("ALERT_CHANNELS_FILE"),
                 "bot": settings.get("SETTINGS_BOT_FILE"),
                 "restart_url": settings.get("SETTINGS_RESTART_URL"),
                 "containers": {s: f"{project}-{s}-1"
                                for s in ("alerting", "monitor", "connector-leakradar")},
                 "leakradar": settings.get("SETTINGS_LEAKRADAR_KEY_FILE", "") or None,
                 "reveal_url": settings.get("LEAKRADAR_REVEAL_URL", ""),  # full post links (#161)
                 "state": settings.get("SETTINGS_STATE_DIR", "") or None,  # upgrade check (#167)
                 "upgrade": settings.get("SETTINGS_UPGRADE_DIR", "") or None,  # one-click (#172)
                 "backup": settings.get("SETTINGS_BACKUP_DIR", "") or None,  # Backups tab (#282)
                 "alert_lang": settings.get("ALERT_LANG", "en")}  # fmt: skip
    app = web.App(functools.partial(make_api, url), channel_names(),
                  settings.get("SETTINGS_LANG", "en"),
                  settings.get_int("SETTINGS_SESSION_MINUTES", 60), hosts=hosts,
                  health_file=settings.get("SETTINGS_HEALTH_FILE", "") or None,
                  setup=setup)  # fmt: skip
    port = settings.get_int("SETTINGS_PORT", 8090)
    logging.getLogger("service_settings").info("settings page on port %d", port)
    web.serve(app, settings.get("SETTINGS_HOST", "127.0.0.1"), port).serve_forever()


if __name__ == "__main__":
    main()
