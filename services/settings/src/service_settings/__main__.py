"""Serve the settings page (#34). Setup: README.md.

uv run python -m service_settings   # http://127.0.0.1:8090
"""

import logging
import os
import re

import pycti

from hex_common import settings
from service_settings import web


def channel_names(environ=os.environ) -> list[str]:
    """Channel names from ALERT_CHANNEL_<NAME> (deploy/alert-channels.env); addresses unused."""
    return sorted(
        k[len("ALERT_CHANNEL_") :].lower()
        for k, v in environ.items()
        if k.startswith("ALERT_CHANNEL_")
        and v.strip()
        and re.fullmatch(r"[a-z0-9_]+", k[len("ALERT_CHANNEL_") :].lower())
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("api", "worker"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    url = settings.get("OPENCTI_URL", "http://127.0.0.1:8080")

    def make_api(auth: str):  # one client per signed-in user, with that user's credentials
        # pycti needs a token argument; the Authorization header from custom_headers replaces its
        # Bearer header (build_request_headers applies custom headers last)
        return pycti.OpenCTIApiClient(url, "user-credentials", log_level="error",
                                      perform_health_check=False,
                                      custom_headers=f"Authorization:{auth}")  # fmt: skip

    # Host names the page answers to (DNS rebinding guard); add one if it is reached by another
    hosts = [
        h.strip().lower() for h in settings.get("SETTINGS_HOSTS", "127.0.0.1,localhost").split(",")
    ]
    setup = None
    if settings.get("ALERT_CHANNELS_FILE", ""):  # the Setup tab (#117): compose sets these
        project = settings.get("SETTINGS_PROJECT")
        setup = {"channels": settings.get("ALERT_CHANNELS_FILE"),
                 "bot": settings.get("SETTINGS_BOT_FILE"),
                 "restart_url": settings.get("SETTINGS_RESTART_URL"),
                 "containers": {s: f"{project}-{s}-1" for s in ("alerting", "monitor")},
                 "alert_lang": settings.get("ALERT_LANG", "en")}  # fmt: skip
    app = web.App(make_api, channel_names(), settings.get("SETTINGS_LANG", "en"),
                  settings.get_int("SETTINGS_SESSION_MINUTES", 60), hosts=hosts,
                  health_file=settings.get("SETTINGS_HEALTH_FILE", "") or None,
                  setup=setup)  # fmt: skip
    port = settings.get_int("SETTINGS_PORT", 8090)
    logging.getLogger("service_settings").info("settings page on port %d", port)
    web.serve(app, settings.get("SETTINGS_HOST", "127.0.0.1"), port).serve_forever()


if __name__ == "__main__":
    main()
