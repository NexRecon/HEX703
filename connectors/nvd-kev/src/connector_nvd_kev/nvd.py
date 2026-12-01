"""NVD CVE API 2.0, within NVD's rate limits: one CVE, or every CVE modified in a period.

NVD allows 50 requests per 30 seconds with an API key and 5 without; the client waits between
requests to stay under that. A busy NVD answers 403/429/5xx: the request is retried after a
pause, and a CVE that still fails is skipped for this pass (the next pass asks again).
"""

import logging
import time
from datetime import datetime, timedelta

import requests

URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
GAP_WITH_KEY, GAP_WITHOUT_KEY = 0.7, 6.5  # seconds between requests, a little under the limits
RETRY_WAIT = 30
RETRIES = 3
PAGE = 2000  # NVD's largest page
MAX_RANGE = timedelta(days=120)  # NVD's longest lastMod range per request
MIN_RANGE = timedelta(minutes=1)  # a window this short that still changes is left for later

log = logging.getLogger(__name__)


class NvdError(Exception):
    """NVD did not answer this CVE after the retries."""


class NvdClient:
    def __init__(self, api_key: str | None, session=None, sleep=time.sleep):
        self.session = session or requests.Session()
        self.headers = {"apiKey": api_key} if api_key else {}
        self.gap = GAP_WITH_KEY if api_key else GAP_WITHOUT_KEY
        self.sleep = sleep
        self._last = 0.0

    def _get(self, params: dict, what: str) -> dict | None:
        """One NVD answer (JSON); None on 404. Retried while NVD is busy, then NvdError."""
        for attempt in range(1, RETRIES + 1):
            self.sleep(max(0.0, self._last + self.gap - time.monotonic()))
            self._last = time.monotonic()
            try:
                r = self.session.get(URL, params=params, headers=self.headers, timeout=60)
            except requests.RequestException as e:
                status = type(e).__name__
            else:
                status = r.status_code
                if status == 404:
                    return None
                if status == 200:
                    try:
                        answer = r.json()
                        if isinstance(answer, dict):
                            return answer
                    except ValueError:
                        pass
                    status = "unreadable answer"  # retried like a busy NVD
            log.warning("NVD %s: %s (try %d of %d)", what, status, attempt, RETRIES)
            if attempt < RETRIES:
                self.sleep(RETRY_WAIT)
        raise NvdError(f"{what}: NVD did not answer ({status})")

    def cve(self, cve_id: str) -> dict | None:
        """The NVD record ("cve" object) or None when NVD has no such CVE."""
        answer = self._get({"cveId": cve_id}, cve_id)
        found = (answer or {}).get("vulnerabilities") or []
        if not isinstance(found, list) or not all(isinstance(v, dict) for v in found):
            raise NvdError(f"{cve_id}: unreadable answer")
        return found[0].get("cve") if found else None

    def modified(self, start: datetime, end: datetime):
        """Every NVD record last modified in [start, end): yields (stop, records) for each window
        read in full, in time order, so the caller knows how far the read got.

        A record modified again while a window is being paged leaves it and shifts the rest by
        one, which could skip a record at a page edge. Such a read is never used: the window is
        halved and read again (a window that fits one page cannot shift), and widened again after
        each full read. At MIN_RANGE it is an NvdError: the caller asks again later from there."""
        span = MAX_RANGE
        while start < end:
            stop = min(start + span, end)
            found = self._window(start, stop)
            if found is None:
                span = (stop - start) / 2
                if span < MIN_RANGE:
                    window = "..".join(t.isoformat(timespec="milliseconds") for t in (start, stop))
                    raise NvdError(f"modified {window}: no complete read")
                log.warning("NVD changed during %s..%s: reading a shorter period", start, stop)
                continue
            yield stop, list(found.values())
            start, span = stop, min(2 * span, MAX_RANGE)

    def _window(self, start: datetime, stop: datetime) -> dict | None:
        """One window's records by CVE id; None when the read is not complete: NVD's total moved
        meanwhile, or fewer CVEs came than that total."""
        found, odd, index, total = {}, set(), 0, None
        what = f"modified {start:%Y-%m-%d}..{stop:%Y-%m-%d}"
        while True:
            params = {"lastModStartDate": start.isoformat(timespec="milliseconds"),
                      "lastModEndDate": stop.isoformat(timespec="milliseconds"),
                      "resultsPerPage": PAGE, "startIndex": index}  # fmt: skip
            answer = self._get(params, what)
            if answer is None:  # a 404 is not "nothing modified"
                raise NvdError(f"{what}: NVD answered 404")
            if not isinstance(answer.get("totalResults"), int):  # nor is an answer without a total
                raise NvdError(f"{what}: unreadable answer")
            rows = answer.get("vulnerabilities") or []
            if total is None:
                total = answer["totalResults"]
            elif answer["totalResults"] != total:
                return None
            for row in rows:
                cve = row.get("cve") if isinstance(row, dict) else None
                if isinstance(cve, dict) and cve.get("id"):
                    found[cve["id"]] = cve
                else:  # counted once, as a CVE is: it must not stop the read here for good
                    odd.add(repr(row))
            index += len(rows)
            if not rows or index >= total:
                if len(found) + len(odd) < total:
                    return None
                for row in odd:
                    log.error("NVD %s: a record without a CVE id is skipped: %.200s", what, row)
                return found
