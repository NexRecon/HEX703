"""Link what report text names, for reports that have no links, every few minutes (#94).

    OPENCTI_TOKEN_FILE=... uv run python -m connector_report_links

Setup and settings: README.md.
"""

import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pycti

from connector_report_links import links, reports
from hex_common import countries, settings, stix_import

log = logging.getLogger("connector_report_links")


RETRY_DAYS = 7  # a report with links that failed is tried again on each pass for this long


def scan(api, since: str, retry: dict, known, link, save=lambda since, retry: None) -> tuple:
    """One pass: reports created at or after `since`, then those in `retry`. `link(report_id,
    objects, ids)` imports and links -> the ids it could not link; `save(since, retry)` keeps
    the point and what is left after each report. A report with links that failed stays in
    `retry` ({report id: {"created_at", "first": iso date, "left": ids, [] = all}}) and is not
    read as new again, so it holds up no other. Returns (since, counts)."""
    counts = {"reports": 0, "linked": 0, "objects": 0, "failed": 0}
    now = datetime.now(UTC)

    def attempt(r: dict) -> None:
        new_entry = {"created_at": r["created_at"], "first": now.isoformat(), "left": []}
        entry = retry.pop(r["id"], new_entry)  # put back at the end: the others get their turn
        last = now - datetime.fromisoformat(entry["first"]) > timedelta(days=RETRY_DAYS)
        counts["reports"] += 1
        try:
            new, ids = links.objects(f"{r['name']}\n{r.get('description') or ''}", known)
            if left := entry["left"]:
                ids = [i for i in ids if i in left]
                new = [o for o in new if o.id in left or o is links.AUTHOR]
            if ids:
                retry[r["id"]] = entry  # kept before linking: a stop half-way loses no link, as
                save(since, retry)  # a report with some links is no longer found as unlinked
                entry["left"] = link(r["id"], new, ids)
                linked = len(ids) - len(entry["left"])
                counts["linked"] += bool(linked)
                counts["objects"] += linked
                if entry["left"]:
                    raise ValueError(f"{len(entry['left'])} of {len(ids)} links failed")
            retry.pop(r["id"], None)
        except OSError:  # OpenCTI unreachable: stop the pass, the next one tries this again
            raise
        except Exception as e:  # e.g. a value OpenCTI rejects: tell, move on
            then = f"given up after {RETRY_DAYS} days" if last else "tried again next pass"
            log.error("report %s (%s), %s: %s: %s", r["id"], r["name"][:60], then,
                      type(e).__name__, e)  # fmt: skip
            counts["failed"] += 1
            if last:
                retry.pop(r["id"], None)
            else:
                retry[r["id"]] = entry
        save(since, retry)

    waiting = list(retry)
    for r in reports.newer_than(api, since):
        since = r["created_at"]
        if r["id"] not in retry:
            attempt(r)
    for report_id in waiting:
        if r := reports.one(api, report_id, retry[report_id]["created_at"]):
            attempt(r)
        else:  # deleted, or labelled hex-no-links
            del retry[report_id]
            save(since, retry)
    return since, counts


def load_state(path: Path, first_days: int) -> tuple[str, dict]:
    if path.is_file():
        data = json.loads(path.read_text())
        return data["since"], data.get("retry", {})
    return (datetime.now(UTC) - timedelta(days=first_days)).isoformat(), {}


def save_state(path: Path, since: str, retry: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"since": since, "retry": retry}))
    os.replace(tmp, path)


def link(api, report_id: str, new: list, ids: list[str]) -> list[str]:
    """Import the objects and add each id to the report -> the ids that could not be added."""
    if new:
        # update=False: new objects are created; existing ones (a CVE, an observable another
        # source made) are only linked, never overwritten
        stix_import.import_bundle(api, links.bundle(new), update=False)  # logs rejections
    left, why = [], None
    for ref in ids:
        try:
            api.report.add_stix_object_or_stix_relationship(
                id=report_id, stixObjectOrStixRelationshipId=ref
            )
        except OSError:
            raise
        except Exception as e:  # one value OpenCTI rejected must not cost the other links
            left.append(ref)
            why = why or e
    if left:
        log.error("report %s: not linked: %s (%s)", report_id, ", ".join(left[:20]), why)
    return left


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

    while True:
        since, retry = load_state(state, first_days)
        try:
            since, counts = scan(api, since, retry, countries.read(api), partial(link, api),
                                 partial(save_state, state))  # fmt: skip
        except Exception as e:  # OpenCTI down for a moment: resume from the saved point
            log.error("pass failed: %s: %s", type(e).__name__, e)
        else:
            log.info("pass done: %s, %d waiting for another try",
                     ", ".join(f"{v} {k}" for k, v in counts.items()), len(retry))  # fmt: skip
        time.sleep(every)


if __name__ == "__main__":
    main()
