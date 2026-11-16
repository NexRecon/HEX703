"""Pull LeakRadar notification runs, map them to STIX and import them into OpenCTI.

    LEAKRADAR_TOKEN_FILE=... uv run python -m connector_leakradar      # dry run (default)
    LEAKRADAR_DRY_RUN=false OPENCTI_TOKEN_FILE=... uv run python -m connector_leakradar

A dry run maps and scores everything and logs one line per run; it sends nothing. Findings
are scored against the watchlist in OpenCTI (D9), read whenever OPENCTI_TOKEN_FILE is set
(also in a dry run); without it every finding scores as "no watchlist match". Importing
the same run twice changes nothing new: every STIX id is deterministic (stix.py).
"""

import logging

import pycti

from connector_leakradar import stix
from connector_leakradar.client import LeakRadarClient
from hex_common import settings, watchlist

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


def pull(client: LeakRadarClient, runs: int, send=None, terms=()) -> int:
    """Map the newest runs; hand each run's bundle to `send` (None = dry run).
    A run that cannot be mapped is logged and skipped; the next pull tries it again.
    Returns the number of runs skipped."""
    values, skipped = monitors(client), 0
    for run in client.notification_runs(page_size=runs):
        value = run.get("notification_value") or values.get(run.get("notification_id"))
        items = client.run_items(run["id"])
        try:
            objects = [o for item in items for o in stix.item_objects(item, run, value, terms)]
        except stix.ShapeError as e:
            log.error("run %s skipped: %s", run["id"], e)
            skipped += 1
            continue
        reports = sum(o.type == "report" for o in objects)
        top = max((o.get("x_opencti_score", 0) for o in objects if o.type != "report"), default=0)
        if send and objects:
            send(stix.bundle(objects).serialize())
        log.info(
            "run %s %s: %s, %d items -> %d reports, top score %d (%s)",
            run["id"],
            run.get("sent_at"),
            value,
            len(items),
            reports,
            top,
            "sent" if send else "dry run, nothing sent",
        )
    return skipped


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    client = LeakRadarClient(settings.secret("LEAKRADAR_TOKEN"))
    dry = settings.get_bool("LEAKRADAR_DRY_RUN", True)
    send, terms = None, []
    if not dry or settings.get("OPENCTI_TOKEN_FILE", ""):
        api = pycti.OpenCTIApiClient(
            settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
            settings.secret("OPENCTI_TOKEN"),
            log_level="error",
        )
        terms = watchlist.read(api)
        log.info("watchlist: %d terms", len(terms))
        if not dry:

            def send(bundle_json: str) -> None:
                api.stix2.import_bundle_from_json(bundle_json, update=True)

    else:
        log.warning("OPENCTI_TOKEN_FILE not set: watchlist not read, nothing will match")
    skipped = pull(client, settings.get_int("LEAKRADAR_RUNS", 20), send, terms)
    raise SystemExit(1 if skipped else 0)


if __name__ == "__main__":
    main()
