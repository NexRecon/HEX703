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
from hex_common import countries, heartbeat, settings, stix_import

log = logging.getLogger("connector_report_links")


RETRY_DAYS = 7  # a report with links that failed is tried again for this long,
RETRY_TRIES = 3  # and at least this often (the connector may have been stopped meanwhile)
RETRY_BATCH = 100  # waiting reports tried in one pass, in turn; by_id reads at most 200


def scan(api, since: str, retry: dict, known, link, save=lambda since, retry: None) -> tuple:
    """One pass: reports created at or after `since`, then the next RETRY_BATCH of `retry`.
    `link(report_id, objects, left)` imports, links, and takes each linked id out of `left`;
    `save(since, retry)` keeps the point and what is left after each report. A report with links
    that failed stays in `retry` ({report id: {"created_at", "first": iso date, "tries", "left":
    ids, None = not known yet}}) and is not read as new again. Returns (since, counts)."""
    counts = {"reports": 0, "linked": 0, "objects": 0, "failed": 0, "not found": 0}
    now = datetime.now(UTC)

    def expired(entry: dict) -> bool:
        age = now - datetime.fromisoformat(entry["first"])
        return age > timedelta(days=RETRY_DAYS) and entry["tries"] >= RETRY_TRIES

    def failed(report_id: str, entry: dict, why) -> None:
        entry["given_up"] = expired(entry)  # kept while a read from `since` can return it
        then = f"given up after {RETRY_DAYS} days" if entry["given_up"] else "tried again later"
        log.error("report %s, %s: %s: %s", report_id, then, type(why).__name__, why)
        counts["failed"] += 1
        save(since, retry)

    def attempt(r: dict) -> None:
        entry = retry.pop(r["id"], None) or {
            "created_at": r["created_at"],
            "first": now.isoformat(),
            "tries": 0,
            "left": None,
        }
        retry[r["id"]] = entry  # at the end: the others get their turn
        entry["tries"] += 1
        counts["reports"] += 1
        try:
            new, ids = links.objects(f"{r['name']}\n{r.get('description') or ''}", known)
            if entry["left"] is not None:
                ids = entry["left"]  # not read from the text again: a country list that is
                # short for a moment must not drop one
                new = [o for o in new if o.id in ids or o is links.AUTHOR]
            if ids:
                entry["left"] = list(ids)
                save(since, retry)  # before linking: a report with some links is not unlinked,
                link(r["id"], new, entry["left"])  # so only this finds it after a stop half-way
                linked = len(ids) - len(entry["left"])
                counts["linked"] += bool(linked)
                counts["objects"] += linked
                if entry["left"]:
                    raise ValueError(f"{len(entry['left'])} of {len(ids)} links failed")
        except OSError as e:  # OpenCTI unreachable: stop the pass, a later one tries this again
            failed(r["id"], entry, e)
            raise
        except Exception as e:  # e.g. a value OpenCTI rejects: tell, move on
            failed(r["id"], entry, e)
        else:
            del retry[r["id"]]
            save(since, retry)

    for report_id, entry in list(retry.items()):
        if entry.get("given_up") and entry["created_at"] < since:
            del retry[report_id]
    waiting = [i for i, entry in retry.items() if not entry.get("given_up")][:RETRY_BATCH]
    for r in reports.newer_than(api, since):
        since = r["created_at"]
        if r["id"] not in retry:
            attempt(r)
    if not waiting:
        return since, counts
    for report_id in waiting:  # to the end before the read: one that fails must not repeat
        retry[report_id] = retry.pop(report_id)
    save(since, retry)
    found = reports.by_id(api, waiting)
    for report_id in waiting:
        if report_id in found:
            attempt(found[report_id])
            continue
        entry = retry[report_id]  # deleted, opted out, or OpenCTI did not show it this time
        entry["tries"] += 1
        counts["not found"] += 1
        if expired(entry):
            failed(report_id, entry, LookupError("not found (or labelled, or no source link)"))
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


def link(api, report_id: str, new: list, left: list[str]) -> None:
    """Import the objects and add each id in `left` to the report, taking out each one added."""
    if new:
        # update=False: new objects are created; existing ones (a CVE, an observable another
        # source made) are only linked, never overwritten
        stix_import.import_bundle(api, links.bundle(new), update=False)  # logs rejections
    why = None
    for ref in list(left):
        try:
            api.report.add_stix_object_or_stix_relationship(
                id=report_id, stixObjectOrStixRelationshipId=ref
            )
            left.remove(ref)
        except OSError:
            raise
        except Exception as e:  # one value OpenCTI rejected must not cost the other links
            why = why or e
    if left:
        log.error("report %s: not linked: %s (%s)", report_id, ", ".join(left[:20]), why)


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

    heartbeat.start(every)
    while True:
        since, retry = load_state(state, first_days)
        try:
            since, counts = scan(api, since, retry, countries.read(api), partial(link, api),
                                 partial(save_state, state))  # fmt: skip
        except Exception as e:  # OpenCTI down for a moment: resume from the saved point
            log.error("pass failed: %s: %s", type(e).__name__, e)
        else:
            heartbeat.beat(every)
            log.info("pass done: %s, %d waiting for another try",
                     ", ".join(f"{v} {k}" for k, v in counts.items()),
                     sum(not e.get("given_up") for e in retry.values()))  # fmt: skip
        time.sleep(every)


if __name__ == "__main__":
    main()
