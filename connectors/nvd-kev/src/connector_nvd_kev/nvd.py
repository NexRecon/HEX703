"""NVD CVE API 2.0, one CVE at a time, within NVD's rate limits.

NVD allows 50 requests per 30 seconds with an API key and 5 without; the client waits between
requests to stay under that. A busy NVD answers 403/429/5xx: the request is retried after a
pause, and a CVE that still fails is skipped for this pass (the next pass asks again).
"""

import logging
import time

import requests

URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
GAP_WITH_KEY, GAP_WITHOUT_KEY = 0.7, 6.5  # seconds between requests, a little under the limits
RETRY_WAIT = 30
RETRIES = 3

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

    def cve(self, cve_id: str) -> dict | None:
        """The NVD record ("cve" object) or None when NVD has no such CVE."""
        for attempt in range(1, RETRIES + 1):
            self.sleep(max(0.0, self._last + self.gap - time.monotonic()))
            self._last = time.monotonic()
            try:
                r = self.session.get(
                    URL, params={"cveId": cve_id}, headers=self.headers, timeout=30
                )
            except requests.RequestException as e:
                status = type(e).__name__
            else:
                status = r.status_code
                if status == 404:
                    return None
                if status == 200:
                    try:
                        found = r.json().get("vulnerabilities") or []
                        return found[0]["cve"] if found else None
                    except (ValueError, AttributeError, KeyError, IndexError):
                        status = "unreadable answer"  # retried like a busy NVD
            log.warning("NVD %s: %s (try %d of %d)", cve_id, status, attempt, RETRIES)
            if attempt < RETRIES:
                self.sleep(RETRY_WAIT)
        raise NvdError(f"{cve_id}: NVD did not answer ({status})")
