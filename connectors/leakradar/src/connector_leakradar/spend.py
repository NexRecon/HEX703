"""Opt-in LeakRadar point spending (D13, #56). The only code that can spend points.

A finding is unlocked only when all of these hold:
  1. LEAKRADAR_SPEND_ENABLED=true (default false; PaidClient refuses to exist otherwise)
  2. an analyst put the label leakradar:unlock on its Report in OpenCTI
  3. today's points stay within LEAKRADAR_SPEND_DAILY_CAP
  4. the ledger shows it was not bought before

The ledger entry is written before the call: a crash mid-unlock leaves the record marked,
so it is never bought twice (check LeakRadar's /profile/unlocked by hand instead), and an
uncertain spend still counts against the cap. A spend is never retried.

    LEAKRADAR_SPEND_ENABLED=true LEAKRADAR_LEDGER_FILE=... OPENCTI_TOKEN_FILE=... \\
      LEAKRADAR_TOKEN_FILE=... uv run python -m connector_leakradar.spend

Ported from hex-platform collectors/leakradar/approval_watcher.py and stealer_log.py (D8).
"""

import datetime
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from connector_leakradar import stix
from connector_leakradar.client import _NO_REDIRECTS, BASE_URL, USER_AGENT, SpendRefused
from connector_leakradar.redact import redact

APPROVE_LABEL = "leakradar:unlock"
DONE_LABEL = "leakradar:unlocked"
FAILED_LABEL = "leakradar:unlock-failed"

# (method, path) pairs that spend; nothing else can be sent from here.
PAID_PATHS = [
    ("POST", re.compile(r"/notification_runs/\d+/leaks/unlock")),
    ("GET", re.compile(r"/search/raw/part")),
]

log = logging.getLogger("connector_leakradar.spend")


class PaidClient:
    def __init__(self, token: str, enabled: bool, base_url: str = BASE_URL, timeout: float = 60.0,
                 opener=None):  # fmt: skip
        if not enabled:
            raise SpendRefused("LEAKRADAR_SPEND_ENABLED is off: no point can be spent")
        if not token:
            raise SpendRefused("LeakRadar token is empty")
        self._token, self.base_url, self.timeout = token, base_url.rstrip("/"), timeout
        self._open = opener or _NO_REDIRECTS.open

    def _spend(self, method: str, path: str, params: dict):
        if not any(m == method and p.fullmatch(path) for m, p in PAID_PATHS):
            raise SpendRefused(f"refusing {method} {path}: not a known unlock call")
        url = f"{self.base_url}{path}?{urllib.parse.urlencode(params)}"
        request = urllib.request.Request(url, method=method, headers={
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        })  # fmt: skip
        try:  # exactly one attempt: a retried spend could be billed twice
            with self._open(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            e.close()
            raise SpendRefused(f"LeakRadar {method} {path}: {e.code}") from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            raise SpendRefused(f"LeakRadar {method} {path}: {type(e).__name__}") from None

    def unlock_credential(self, run_id: int, search: str) -> list[dict]:
        """One point: the record in this run matching `search` (max=1 is the safety rail)."""
        data = self._spend(
            "POST", f"/notification_runs/{int(run_id)}/leaks/unlock", {"max": 1, "search": search}
        )
        items = data.get("items") if isinstance(data, dict) else data
        return items if isinstance(items, list) else []

    def unlock_raw_part(self, container_id: int, entry_path: str, seq: int) -> str:
        """One point: the exact block of a leaked file, as text (plaintext passwords)."""
        data = self._spend("GET", "/search/raw/part", {
            "container_id": int(container_id), "entry_path": entry_path, "seq": int(seq),
            "auto_unlock": "true",
        })  # fmt: skip
        return str(data.get("text") or "") if isinstance(data, dict) else ""


class Ledger:
    """item id -> {state, at}. Unreadable means stop: never assume nothing was spent."""

    def __init__(self, path: str):
        self.path = Path(path)
        try:
            self.entries = json.loads(self.path.read_text("utf-8"))
        except FileNotFoundError:
            self.entries = {}
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"spend ledger {path} unreadable; refusing to spend") from None
        if not isinstance(self.entries, dict):
            raise RuntimeError(f"spend ledger {path} is not a JSON object; refusing to spend")

    def __contains__(self, key: str) -> bool:
        return key in self.entries

    def record(self, key: str, state: str) -> None:
        self.entries[key] = {"state": state, "at": datetime.datetime.now(datetime.UTC).isoformat()}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.entries, indent=1), "utf-8")
        tmp.replace(self.path)  # an OSError here stops the run before the spend

    def spent_today(self) -> int:
        today = datetime.datetime.now(datetime.UTC).date().isoformat()
        return sum(e["at"].startswith(today) for e in self.entries.values())


# --- raw part: keep only our credentials, never the password ------------------------------

_LABELS = {
    "soft": "software", "software": "software", "browser": "software",
    "url": "url", "host": "url", "hostname": "url", "site": "url",
    "user": "username", "username": "username", "login": "username", "email": "username",
    "pass": "password", "password": "password", "pwd": "password",
}  # fmt: skip
_LINE = re.compile(
    rf"^\s*({'|'.join(sorted(_LABELS, key=len, reverse=True))})\s*[:=]\s*(.*)$", re.I
)


def password_strength(password: str) -> int:
    """LeakRadar's 0-4 scale, computed so the value itself can be dropped at once."""
    if len(password) <= 4:
        return 0
    classes = sum(bool(re.search(p, password)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^\w]"))
    if len(password) <= 7:
        return 1 if classes <= 2 else 2
    if len(password) <= 11:
        return 2 if classes <= 2 else 3
    return 3 if classes <= 2 else 4


def credentials_matching(text: str, needle: str) -> list[dict]:
    """Stanzas (SOFT/URL/USER/PASS blocks) that name our monitored value, as credential
    items without the password. Other people's credentials in the block are dropped."""
    stanzas, cur = [], {}
    for line in text.splitlines():
        m = _LINE.match(line)
        if not line.strip() or (m and _LABELS[m.group(1).lower()] in cur):
            stanzas, cur = stanzas + ([cur] if cur else []), {}
        if m:
            cur[_LABELS[m.group(1).lower()]] = m.group(2).strip()
    stanzas += [cur] if cur else []
    needle = needle.lower()
    out = []
    for s in stanzas:
        url, user = s.get("url", ""), s.get("username", "")
        host = url.lower().split("//")[-1].split("/")[0].split(":")[0].split("@")[-1]
        if needle in (host, user.lower()) or host.endswith("." + needle) or \
                user.lower().endswith("@" + needle):  # fmt: skip
            out.append({
                "url": url, "username": user, "is_email": "@" in user, "unlocked": True,
                "has_password": bool(s.get("password")),
                "password_strength": password_strength(s.get("password", "")),
                "software": s.get("software", ""),
            })  # fmt: skip
    return out


# --- the approval loop -------------------------------------------------------------------


def _locator(report: dict) -> dict | None:
    for ref in report.get("externalReferences") or []:
        if ref.get("source_name") == "leakradar":
            try:
                return json.loads(ref.get("description") or "")
            except json.JSONDecodeError:
                return None
    return None


def unlock_approved(api, paid: PaidClient, ledger: Ledger, cap: int, terms=()) -> int:
    """Unlock every approved, not yet bought finding within the cap. Returns points spent."""
    approved = {"mode": "and", "filterGroups": [],
                "filters": [{"key": ["objectLabel"], "values": [APPROVE_LABEL]}]}  # fmt: skip
    spent = 0
    for report in api.report.list(filters=approved, getAll=True):
        loc = _locator(report)
        if not loc or not loc.get("item_id"):
            log.error("report %s is approved but has no LeakRadar locator", report["id"])
            _relabel(api, report["id"], FAILED_LABEL)
            continue
        key = str(loc["item_id"])
        if key in ledger:
            log.info("%s was bought before: no point spent", key)
            _relabel(api, report["id"], DONE_LABEL)
            continue
        if ledger.spent_today() >= cap:
            log.warning("daily cap of %d points reached; %s waits for tomorrow", cap, key)
            break
        ledger.record(key, "committed")  # before the call: never bought twice
        spent += 1
        try:
            items = _unlock(paid, loc)
        except SpendRefused as e:
            ledger.record(key, "unknown")  # may have been billed; still counts today
            log.error("unlock of %s failed: %s", key, e)
            _relabel(api, report["id"], FAILED_LABEL)
            continue
        ledger.record(key, "done")
        old = [lab["value"] for lab in report.get("objectLabel") or []]
        dataset = next((x.split(":", 1)[1] for x in old if x.startswith("dataset:")), "unlocked")
        sent_at = report.get("published") or datetime.datetime.now(datetime.UTC).isoformat()
        run = {"id": loc["run_id"], "sent_at": sent_at, "dataset": dataset}
        objects = [o for item in redact(items) for o in stix.credential(item, run, terms)]
        if objects:
            api.stix2.import_bundle_from_json(stix.bundle(objects).serialize(), update=True)
            _drop_stale(api, report, old, objects)
        log.info("unlocked %s: %d credentials of ours", key, len(items))
        _relabel(api, report["id"], DONE_LABEL)
    return spent


def _unlock(paid: PaidClient, loc: dict) -> list[dict]:
    if loc.get("container_id") is not None:
        text = paid.unlock_raw_part(loc["container_id"], loc["entry_path"], loc["seq"])
        found = credentials_matching(text, loc.get("value") or "")
        return [dict(c, id=f"{loc['item_id']}#{n}") for n, c in enumerate(found, 1)]
    return [dict(i, id=f"{loc['item_id']}") for i in
            paid.unlock_credential(loc["run_id"], loc["search"])]  # fmt: skip


def _drop_stale(api, report: dict, old: list, objects: list) -> None:
    """An import adds labels and never removes them: when the unlocked record updated this
    same Report (credentials), drop our labels it no longer has (locked, old severity/risk)."""
    # by name: it carries the LeakRadar item id; OpenCTI keeps its own standard_id for Reports
    new = next((o for o in objects if o.type == "report" and o.name == report.get("name")), None)
    if new is None:
        return
    managed = ("locked", "asset-match")
    for label in old:
        if (label in managed or label.split(":")[0] in ("severity", "risk")) and \
                label not in new.labels:  # fmt: skip
            api.stix_domain_object.remove_label(id=report["id"], label_name=label)


def _relabel(api, report_id: str, label: str) -> None:
    api.stix_domain_object.remove_label(id=report_id, label_name=APPROVE_LABEL)
    api.stix_domain_object.add_label(id=report_id, label_name=label)


def main() -> None:
    import pycti

    from hex_common import settings, watchlist

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    paid = PaidClient(settings.secret("LEAKRADAR_TOKEN"),
                      settings.get_bool("LEAKRADAR_SPEND_ENABLED", False))  # fmt: skip
    ledger = Ledger(settings.get("LEAKRADAR_LEDGER_FILE"))
    api = pycti.OpenCTIApiClient(settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
                                 settings.secret("OPENCTI_TOKEN"), log_level="error")  # fmt: skip
    cap = settings.get_int("LEAKRADAR_SPEND_DAILY_CAP", 5)
    log.info("points spent: %d", unlock_approved(api, paid, ledger, cap, watchlist.read(api)))


if __name__ == "__main__":
    main()
