"""Send LeakRadar alerts to OpenCTI, one Report per alert (#11). Free reads only. Setup: README.

uv run python -m connector_leakradar
"""

import json
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pycti

from connector_leakradar import stix
from connector_leakradar.client import LeakRadarClient
from hex_common import heartbeat, settings, stix_import

log = logging.getLogger("connector_leakradar")


def warn_auto_unlock(client: LeakRadarClient) -> None:
    """LeakRadar spends points on its own for a monitor with auto_unlock on; we cannot stop it."""
    for n in client.notifications():
        if n.get("auto_unlock"):
            log.warning(
                "LeakRadar monitor %s has auto_unlock on: LeakRadar itself spends up to %s "
                "points a day on it. Turn it off in LeakRadar unless that is intended.",
                n.get("id"),
                n.get("max_points"),
            )


def load_since(path: Path, first_run_days: int, now: datetime) -> str:
    """sent_at of the newest run already sent; on the first run, now - first_run_days."""
    try:
        return json.loads(path.read_text())["since"]
    except (OSError, ValueError, KeyError):
        return (now - timedelta(days=first_run_days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def poll(client: LeakRadarClient, send, since: str, reveal: str = "") -> tuple[int, str]:
    """Send every run sent since `since`, oldest first; returns (runs sent, new since).
    sent_after is inclusive, so the newest run comes again next pass: same ids, an update.
    A run whose data cannot become a report is logged and skipped, so it cannot block the runs
    after it (#188); an outage (LeakRadarError, OpenCTI down) still stops the pass for a retry."""
    runs = [r for r in client.notification_runs(since) if isinstance(r.get("sent_at"), str)]
    sent = 0
    for run in sorted(runs, key=lambda r: r["sent_at"]):
        items = client.run_items(run["id"])
        try:
            bundle = stix.bundle(stix.report(run, items, reveal))
        except (ValueError, KeyError, TypeError, AttributeError) as e:  # the run's data
            log.error("LeakRadar run %s skipped: cannot build its report (%s)", run.get("id"),
                      type(e).__name__)  # fmt: skip
        else:
            send(bundle)
            sent += 1
        since = run["sent_at"]
    return sent, since


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    client = LeakRadarClient(settings.secret("LEAKRADAR_TOKEN"))
    api = pycti.OpenCTIApiClient(
        settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
        settings.secret("OPENCTI_TOKEN"),
        log_level="error",
    )
    state = Path(settings.get("LEAKRADAR_STATE_FILE", "leakradar-state.json"))
    every = settings.get_int("LEAKRADAR_POLL_MINUTES", 60) * 60
    first_run_days = settings.get_int("LEAKRADAR_FIRST_RUN_DAYS", 60)
    reveal = settings.get("LEAKRADAR_REVEAL_URL", "")  # the settings page's full-post view (#145)

    def send(bundle_json: str) -> None:
        stix_import.import_bundle(api, bundle_json)  # a rejected object is logged (#189)

    heartbeat.start(every)
    while True:
        since = load_since(state, first_run_days, datetime.now(UTC))
        try:
            warn_auto_unlock(client)
            sent, since = poll(client, send, since, reveal)
        except Exception as e:  # LeakRadar or OpenCTI down for a moment: retry next pass
            log.error("pass skipped: %s: %s", type(e).__name__, e)
        else:
            state.write_text(json.dumps({"since": since}))
            heartbeat.beat(every)
            log.info("%d LeakRadar alerts sent to OpenCTI", sent)
        time.sleep(every)


if __name__ == "__main__":
    main()
