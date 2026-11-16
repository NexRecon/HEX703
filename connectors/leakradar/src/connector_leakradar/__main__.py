"""Pull LeakRadar notification runs, map them to STIX and import them into OpenCTI.

    LEAKRADAR_TOKEN_FILE=... uv run python -m connector_leakradar      # dry run (default)
    LEAKRADAR_DRY_RUN=false OPENCTI_TOKEN_FILE=... uv run python -m connector_leakradar

A dry run maps everything and logs one line per run; it sends nothing. Importing the same
run twice changes nothing new: every STIX id is deterministic (stix.py).
"""

import logging

from connector_leakradar import stix
from connector_leakradar.client import LeakRadarClient
from hex_common import settings

log = logging.getLogger("connector_leakradar")


def monitors(client: LeakRadarClient) -> dict:
    """notification id -> monitored value. Warns about monitors that spend points."""
    values = {}
    for n in client.notifications():
        if n.get("auto_unlock"):
            log.warning(
                "LeakRadar monitor %s (%s) has auto_unlock on: LeakRadar itself spends up to "
                "%s points a day on it. Turn it off in LeakRadar unless that is intended.",
                n.get("id"),
                n.get("value"),
                n.get("max_points"),
            )
        # raw monitors keep the searched string in filters.q, not in value
        values[n.get("id")] = n.get("value") or (n.get("filters") or {}).get("q")
    return values


def pull(client: LeakRadarClient, runs: int, send=None) -> int:
    """Map the newest runs; hand each run's bundle to `send` (None = dry run).
    A run that cannot be mapped is logged and skipped; the next pull tries it again.
    Returns the number of runs skipped."""
    values, skipped = monitors(client), 0
    for run in client.notification_runs(page_size=runs):
        value = run.get("notification_value") or values.get(run.get("notification_id"))
        items = client.run_items(run["id"])
        try:
            objects = [o for item in items for o in stix.item_objects(item, run, value)]
        except stix.ShapeError as e:
            log.error("run %s skipped: %s", run["id"], e)
            skipped += 1
            continue
        reports = sum(o.type == "report" for o in objects)
        if send and objects:
            send(stix.bundle(objects).serialize())
        log.info(
            "run %s %s: %s, %d items -> %d reports (%s)",
            run["id"],
            run.get("sent_at"),
            value,
            len(items),
            reports,
            "sent" if send else "dry run, nothing sent",
        )
    return skipped


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    client = LeakRadarClient(settings.secret("LEAKRADAR_TOKEN"))
    send = None
    if not settings.get_bool("LEAKRADAR_DRY_RUN", True):
        import pycti  # only needed when sending

        api = pycti.OpenCTIApiClient(
            settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
            settings.secret("OPENCTI_TOKEN"),
            log_level="error",
        )

        def send(bundle_json: str) -> None:
            api.stix2.import_bundle_from_json(bundle_json, update=True)

    skipped = pull(client, settings.get_int("LEAKRADAR_RUNS", 20), send)
    raise SystemExit(1 if skipped else 0)


if __name__ == "__main__":
    main()
