"""Dry run: read what LeakRadar has for us and log a summary; nothing is sent anywhere.

    LEAKRADAR_TOKEN_FILE=... uv run python -m connector_leakradar

Sending to OpenCTI comes with the STIX mapping (#11).
"""

import logging

from connector_leakradar.client import LeakRadarClient
from hex_common import settings

log = logging.getLogger("connector_leakradar")


def dry_run(client: LeakRadarClient, runs: int) -> None:
    for n in client.notifications():
        if n.get("auto_unlock"):
            log.warning(
                "LeakRadar monitor %s (%s) has auto_unlock on: LeakRadar itself spends up to "
                "%s points a day on it. Turn it off in LeakRadar unless that is intended.",
                n.get("id"),
                n.get("value"),
                n.get("max_points"),
            )
    for run in client.notification_runs(page_size=runs):
        items = client.run_items(run["id"])
        log.info(
            "run %s %s: %s %s, %d new, %d items read (dry run, nothing sent)",
            run["id"],
            run.get("sent_at"),
            run.get("notification_type"),
            run.get("notification_value"),
            run.get("new_leaks_count", 0),
            len(items),
        )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    client = LeakRadarClient(settings.secret("LEAKRADAR_TOKEN"))
    dry_run(client, settings.get_int("LEAKRADAR_RUNS", 20))


if __name__ == "__main__":
    main()
