"""Link what report text names, for reports that have no links, every few minutes (#94).

    OPENCTI_TOKEN_FILE=... uv run python -m connector_report_links

Setup and settings: README.md.
"""

import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pycti

from connector_report_links import links, reports
from hex_common import countries, settings, stix_import

log = logging.getLogger("connector_report_links")


def scan(api, since: str, known, link, save=lambda since: None) -> tuple[str, dict]:
    """One pass over reports created at or after `since`. `link(report_id, objects, ids)`
    imports and links; `save(since)` keeps the point after each report. A report whose linking
    fails is logged and passed over, so one bad report cannot stop the others."""
    counts = {"reports": 0, "linked": 0, "objects": 0, "failed": 0}
    for r in reports.newer_than(api, since):
        try:
            new, ids = links.objects(f"{r['name']}\n{r.get('description') or ''}", known)
            if ids:
                link(r["id"], new, ids)
        except OSError:  # OpenCTI unreachable: stop the pass, the next one resumes here
            raise
        except Exception as e:  # e.g. a value OpenCTI rejects: tell, move on
            log.error("report %s (%s): %s: %s", r["id"], r["name"][:60], type(e).__name__, e)
            counts["failed"] += 1
        else:
            if ids:
                counts["linked"] += 1
                counts["objects"] += len(ids)
        counts["reports"] += 1
        since = r["created_at"]
        save(since)
    return since, counts


def load_since(path: Path, first_days: int) -> str:
    if path.is_file():
        return json.loads(path.read_text())["since"]
    return (datetime.now(UTC) - timedelta(days=first_days)).isoformat()


def save_since(path: Path, since: str) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"since": since}))
    os.replace(tmp, path)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("api", "worker"):  # pycti logs every object it imports at INFO
        logging.getLogger(noisy).setLevel(logging.WARNING)
    api = pycti.OpenCTIApiClient(
        settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
        settings.secret("OPENCTI_TOKEN"),
        log_level="error",
    )
    state = Path(settings.get("REPORT_LINKS_STATE_FILE", "report-links-state.json"))
    every = settings.get_int("REPORT_LINKS_INTERVAL_MINUTES", 15) * 60
    first_days = settings.get_int("REPORT_LINKS_FIRST_RUN_DAYS", 30)

    def link(report_id: str, new: list, ids: list[str]) -> None:
        if new:
            # update=False: new objects are created; existing ones (a CVE, an observable another
            # source made) are only linked, never overwritten
            stix_import.import_bundle(api, links.bundle(new), update=False)  # logs rejections
        for ref in ids:
            api.report.add_stix_object_or_stix_relationship(
                id=report_id, stixObjectOrStixRelationshipId=ref
            )

    while True:
        since = load_since(state, first_days)
        try:
            since, counts = scan(
                api, since, countries.read(api), link, lambda s: save_since(state, s)
            )
        except Exception as e:  # OpenCTI down for a moment: resume from the saved point
            log.error("pass failed: %s: %s", type(e).__name__, e)
        else:
            log.info("pass done: %s", ", ".join(f"{v} {k}" for k, v in counts.items()))
        time.sleep(every)


if __name__ == "__main__":
    main()
