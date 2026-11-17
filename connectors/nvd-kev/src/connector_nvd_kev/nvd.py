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
        """Every NVD record last modified in [start, end), in windows and pages NVD allows.

        A record modified again while a window is being paged leaves it and shifts the rest
        by one, which could skip a record at a page edge; NVD's total then changes, and the
        window is read again (records are keyed by CVE id, so a re-read counts nothing twice)."""
        while start < end:
            stop = min(start + MAX_RANGE, end)
            for _ in range(RETRIES):
                found, stable = self._window(start, stop)
                if stable:
                    break
                log.warning("NVD changed during %s..%s: reading it again", start, stop)
            yield from found.values()
            start = stop

    def _window(self, start: datetime, stop: datetime) -> tuple[dict, bool]:
        """One window's records by CVE id, and whether NVD's total held still meanwhile."""
        found, index, total = {}, 0, None
        what = f"modified {start:%Y-%m-%d}..{stop:%Y-%m-%d}"
        while True:
            params = {"lastModStartDate": start.isoformat(timespec="milliseconds"),
                      "lastModEndDate": stop.isoformat(timespec="milliseconds"),
                      "resultsPerPage": PAGE, "startIndex": index}  # fmt: skip
            answer = self._get(params, what)
            if answer is None:  # a 404 is not "nothing modified"
                raise NvdError(f"{what}: NVD answered 404")
            rows = answer.get("vulnerabilities") or []
            if total is None:
                total = answer.get("totalResults", 0)
            elif answer.get("totalResults", 0) != total:
                return found, False
            found |= {v["cve"]["id"]: v["cve"] for v in rows if (v.get("cve") or {}).get("id")}
            index += len(rows)
            if not rows or index >= total:
                return found, True
