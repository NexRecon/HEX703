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

    def make_api(token: str):  # one client per signed-in user, with that user's token
        return pycti.OpenCTIApiClient(url, token, log_level="error", perform_health_check=False)

    # Host names the page answers to (DNS rebinding guard); add one if it is reached by another
    hosts = [
        h.strip().lower() for h in settings.get("SETTINGS_HOSTS", "127.0.0.1,localhost").split(",")
    ]
    app = web.App(make_api, channel_names(), settings.get("SETTINGS_LANG", "en"),
                  settings.get_int("SETTINGS_SESSION_MINUTES", 60), hosts=hosts,
                  health_file=settings.get("SETTINGS_HEALTH_FILE", "") or None)  # fmt: skip
    port = settings.get_int("SETTINGS_PORT", 8090)
    logging.getLogger("service_settings").info("settings page on port %d", port)
    web.serve(app, settings.get("SETTINGS_HOST", "127.0.0.1"), port).serve_forever()


if __name__ == "__main__":
    main()
