"""Fill in NVD details for KEV CVEs that have none, and add CISA's required action, due date and
ransomware use as a Note to each KEV CVE (#75), and mark CVEs with public exploits named by NVD
(#76); then again every NVD_KEV_INTERVAL_HOURS.

    OPENCTI_TOKEN_FILE=... NVD_API_KEY_FILE=... uv run python -m connector_nvd_kev

Setup and settings: README.md.
"""

import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pycti

from connector_nvd_kev import cisa, exploits, kev, nvd, stix
from hex_common import heartbeat, settings, stix_import

log = logging.getLogger("connector_nvd_kev")
BATCH = 50  # vulnerabilities per bundle
GIVE_UP = 5  # failures in a row that end the pass: NVD down or the key refused (403)


def enrich(api_query, client: nvd.NvdClient, send) -> dict:
    """One pass. `api_query`: anything with .query (pycti client); `send(bundle_json)` imports."""
    counts = {"looked up": 0, "enriched": 0, "not in NVD": 0, "failed": 0}
    found, in_a_row = [], 0
    for cve_id in kev.missing(api_query):
        counts["looked up"] += 1
        try:
            record = client.cve(cve_id)
        except nvd.NvdError as e:
            log.error("%s", e)
            counts["failed"] += 1
            in_a_row += 1
            if in_a_row == GIVE_UP:
                log.error(
                    "%d NVD failures in a row: pass stopped (NVD down, or key refused)", in_a_row
                )
                break
            continue
        in_a_row = 0
        if record is None:
            counts["not in NVD"] += 1
            continue
        found.append(stix.vulnerability(record))
        if len(found) == BATCH:
            send(stix.bundle(found))
            counts["enriched"] += len(found)
            found = []
    if found:
        send(stix.bundle(found))
        counts["enriched"] += len(found)
    return counts


def kev_notes(api_query, entries: list[dict], send) -> int:
    """One pass of CISA notes (#75): a Note for each KEV CVE in OpenCTI that has none."""
    todo = cisa.to_note(api_query, entries)
    for i in range(0, len(todo), BATCH):
        send(cisa.bundle([cisa.note(e) for e in todo[i : i + BATCH]]))
    return len(todo)


OVERLAP = timedelta(minutes=10)  # each pass reaches back this far: NVD may publish a change late
PENDING_DAYS = 30  # a tagged CVE not yet in OpenCTI is tried again for this long


def exploit_pass(api_query, client: nvd.NvdClient, send, start: datetime, end: datetime,
                 pending: dict) -> tuple[datetime, int, dict]:  # fmt: skip
    """NVD records modified in [start, end): label and note each CVE in OpenCTI that has a
    reference tagged Exploit (#76). A tagged CVE OpenCTI does not hold yet (the CVE connector
    imports later, or not at all) stays pending and is tried again on later passes.
    `pending`: {cve: {"refs": [...], "seen": iso date}}. Returns (how far NVD was read in full,
    CVEs marked, still pending): what NVD did not give in full is asked again next pass."""
    now = end.isoformat()
    tagged = {c: dict(p) for c, p in pending.items()}
    reached = start
    try:
        for stop, records in client.modified(start - OVERLAP, end):
            for cve in records:
                if refs := exploits.references(cve):
                    seen = tagged.get(cve["id"], {}).get("seen", now)
                    tagged[cve["id"]] = {"refs": refs, "seen": seen}
            reached = max(reached, stop)  # a window inside the overlap must not move it back
    except nvd.NvdError as e:  # what was read is still used, and pending CVEs still tried
        log.error("NVD read in full only up to %s, the next pass goes on from there: %s",
                  reached.isoformat(timespec="seconds"), e)  # fmt: skip
    present = sorted(exploits.in_opencti(api_query, sorted(tagged)))
    for i in range(0, len(present), BATCH):
        batch = present[i : i + BATCH]
        send(exploits.bundle([o for c in batch for o in exploits.objects(c, tagged[c]["refs"])]))
    oldest = end - timedelta(days=PENDING_DAYS)
    left = {c: p for c, p in tagged.items()
            if c not in present and datetime.fromisoformat(p["seen"]) > oldest}  # fmt: skip
    return reached, len(present), left


def load_state(path: Path, first_days: int) -> tuple[datetime, dict]:
    if path.is_file():
        data = json.loads(path.read_text())
        return datetime.fromisoformat(data["exploits_since"]), data.get("pending", {})
    return datetime.now(UTC) - timedelta(days=first_days), {}


def save_state(path: Path, since: datetime, pending: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"exploits_since": since.isoformat(), "pending": pending}))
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
    key = settings.secret("NVD_API_KEY") if settings.get("NVD_API_KEY_FILE", "") else None
    if not key:
        log.warning("no NVD_API_KEY_FILE: NVD allows 5 requests per 30 s, about 10x slower")
    client = nvd.NvdClient(key)
    every = settings.get_int("NVD_KEV_INTERVAL_HOURS", 24) * 3600
    state = Path(settings.get("NVD_KEV_STATE_FILE", "nvd-kev-state.json"))
    first_days = settings.get_int("NVD_EXPLOIT_FIRST_RUN_DAYS")

    def send(bundle_json: str) -> None:
        stix_import.import_bundle(api, bundle_json)  # a rejected object is logged (#189)

    heartbeat.start(every)
    while True:
        done = 0  # of the three parts below
        started = time.monotonic()
        try:
            counts = enrich(api, client, send)
        except Exception as e:  # OpenCTI down for a moment: try again next pass
            log.error("pass failed: %s: %s", type(e).__name__, e)
        else:
            done += counts["failed"] < max(GIVE_UP, counts["looked up"])  # NVD answered
            took = round(time.monotonic() - started)
            log.info(
                "pass done in %d s: %s", took, ", ".join(f"{v} {k}" for k, v in counts.items())
            )
        try:  # exploits named by NVD since the last pass; a failed pass is redone next time
            end = datetime.now(UTC)
            since, pending = load_state(state, first_days)
            reached, marked, pending = exploit_pass(api, client, send, since, end, pending)
            save_state(state, reached, pending)
            done += reached >= end
            log.info("CVEs marked %s: %d (%d tagged, not in OpenCTI yet)", exploits.LABEL,
                     marked, len(pending))  # fmt: skip
        except Exception as e:
            log.error("exploit pass failed: %s: %s", type(e).__name__, e)
        try:  # its own try: NVD trouble must not hold up CISA's notes, nor the other way round
            log.info("CISA KEV notes added: %d", kev_notes(api, cisa.catalog(), send))
            done += 1
        except Exception as e:
            log.error("CISA KEV notes failed: %s: %s", type(e).__name__, e)
        if done == 3:
            heartbeat.beat(every)
        time.sleep(every)


if __name__ == "__main__":
    main()
