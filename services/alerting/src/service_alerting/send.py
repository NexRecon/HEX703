"""Deliver alerts (#17): Telegram through HEX703's alerting bot, with a rate limit per chat.

Each destination (kind:address from deploy/alert-channels.env) has its own queue. At most
ALERT_MAX_PER_MINUTE messages go to one destination in any minute (Telegram allows a group
about 20); when more are waiting than the minute has room for, they go out together as one
digest message, so a bulk import that matches a common term cannot flood a chat. A send that
fails stays queued and is tried again (after Telegram's retry_after when it gives one).
`log` destinations are written to the service log. Slack and email come with #106; until then
they are logged with a warning. Texts come from locales/ (ALERT_LANG: en or ar).

Test every configured destination in both languages (#17's done check):
    sudo docker compose -f deploy/docker-compose.yml run --rm alerting \
      python -m service_alerting.send --test
"""

import json
import logging
import os
import sys
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import requests

from hex_common import settings
from hex_common.i18n import LANGS, t
from service_alerting import channels

log = logging.getLogger("service_alerting.send")

LIMIT = 4096  # Telegram's longest message
DIGEST_LINES = 15  # alerts listed by name in a digest; the rest are counted
MAX_QUEUED = 1000  # per destination, while it cannot be reached


class SendError(Exception):
    """retry_after: wait that long before the next try; permanent: retrying cannot help (an
    unknown chat, a revoked token), so the message is dropped."""

    def __init__(self, message: str, retry_after: float = 0, permanent: bool = False):
        super().__init__(message)
        self.retry_after, self.permanent = retry_after, permanent


def telegram(token: str, session=None):
    """-> send(chat_id, text). Errors never carry the URL: it holds the bot token."""
    session = session or requests.Session()
    url = f"https://api.telegram.org/bot{token}/sendMessage"

    def send(chat_id: str, text: str) -> None:
        body = {"chat_id": chat_id, "text": text[:LIMIT], "disable_web_page_preview": True}
        try:
            answer = session.post(url, json=body, timeout=30).json()
            ok = answer.get("ok")
        except Exception as e:  # requests' message includes the URL, so only its type
            raise SendError(f"Telegram not reached ({type(e).__name__})") from None
        if not ok:
            code = answer.get("error_code")
            retry = (answer.get("parameters") or {}).get("retry_after", 0)
            raise SendError(f"Telegram refused ({code}): {answer.get('description')}", retry,
                            permanent=code in (400, 401, 403, 404))  # fmt: skip

    return send


def senders(known: dict) -> dict:
    """kind -> send(address, text); reads the bot token only if a chat is configured."""
    if any(kind == "telegram" for dests in known.values() for kind, _ in dests):
        return {"telegram": telegram(settings.secret("TELEGRAM_BOT_TOKEN"))}
    return {}


class Outbox:
    """Queues per destination; flush() sends what each destination's rate allows.

    With `path`, the queues are kept in that file, so alerts already marked raised but not yet
    sent survive a restart. Sending happens outside the lock: a slow Telegram never blocks
    put(). At most MAX_QUEUED messages wait per destination; older ones are dropped (logged)."""

    def __init__(self, senders: dict, per_minute: int, lang: str, clock=time.monotonic,
                 path: str = ""):  # fmt: skip
        self.senders, self.per_minute, self.lang, self.clock = senders, per_minute, lang, clock
        self.queue = defaultdict(list)  # (kind, address) -> [(text, line)]
        self.sent = defaultdict(deque)  # (kind, address) -> send times in the last minute
        self.hold = {}  # (kind, address) -> no sending before this time
        self.lock = threading.Lock()
        self.path = Path(path) if path else None
        if self.path and self.path.is_file():
            for d in json.loads(self.path.read_text()):
                self.queue[tuple(d["dest"])] = [tuple(x) for x in d["items"]]

    def _save(self) -> None:  # with the lock held
        if self.path:
            data = [{"dest": list(k), "items": v} for k, v in self.queue.items() if v]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            os.replace(tmp, self.path)

    def put(self, destinations: dict, text: str, line: str) -> None:
        """`destinations`: {channel: [(kind, address)]}; `line`: the alert in one line, for
        digests."""
        with self.lock:
            for kind, address in sorted({d for dests in destinations.values() for d in dests}):
                if kind == "log":
                    log.info("ALERT -> log:%s %s", address, text.replace("\n", " | "))
                elif kind not in self.senders:
                    log.warning("not sent to %s:%s (%s comes with #106): %s", kind, address,
                                kind, line)  # fmt: skip
                else:
                    waiting = self.queue[kind, address]
                    waiting.append((text, line))
                    if len(waiting) > MAX_QUEUED:
                        del waiting[0]
                        log.warning("queue for %s:%s full: oldest alert dropped", kind, address)
            self._save()

    def flush(self) -> None:
        with self.lock:
            dests = [d for d, waiting in self.queue.items() if waiting]
        for dest in dests:
            self._flush_one(dest)

    def _take(self, dest) -> tuple[list, list]:
        """With the lock: what may go to `dest` now -> (messages, the queue items they carry)."""
        waiting, now = self.queue[dest], self.clock()
        if not waiting or now < self.hold.get(dest, 0):
            return [], []
        recent = self.sent[dest]
        while recent and now - recent[0] >= 60:
            recent.popleft()
        room = self.per_minute - len(recent)
        if room <= 0:
            return [], []
        taken = waiting[:]
        waiting.clear()
        if len(taken) <= room:
            return [text for text, _ in taken], taken
        lines = [line for _, line in taken]  # a burst: everything waiting in one message
        digest = [t("alert.digest", self.lang, n=len(lines)), *lines[:DIGEST_LINES]]
        if len(lines) > DIGEST_LINES:
            digest.append(t("alert.digest.more", self.lang, n=len(lines) - DIGEST_LINES))
        return ["\n".join(digest)], taken

    def _flush_one(self, dest) -> None:
        with self.lock:
            out, taken = self._take(dest)
        kind, address = dest
        digest = len(out) == 1 and len(taken) > 1
        for i, text in enumerate(out):
            try:
                self.senders[kind](address, text)
            except Exception as e:  # any failure: keep what is left, never resend what went out
                permanent = getattr(e, "permanent", False)
                retry = getattr(e, "retry_after", 0)
                with self.lock:
                    if permanent:
                        log.error("send to %s:%s failed for good, %d dropped: %s", kind, address,
                                  len(taken) if digest else 1, e)  # fmt: skip
                        keep = [] if digest else taken[i + 1 :]
                    else:
                        log.error("send to %s:%s failed, kept for later: %s", kind, address, e)
                        keep = taken if digest else taken[i:]
                        self.hold[dest] = self.clock() + max(retry, 30)
                    self.queue[dest][:0] = keep  # back in front of anything put meanwhile
                    self._save()
                return
            with self.lock:
                self.sent[dest].append(self.clock())
        with self.lock:
            self._save()

    def start(self, every: float = 1.0) -> "Outbox":
        def run():
            while True:
                time.sleep(every)
                try:
                    self.flush()
                except Exception as e:  # never let delivery die silently
                    log.error("delivery: %s: %s", type(e).__name__, e)

        threading.Thread(target=run, daemon=True, name="outbox").start()
        return self


def outbox(known: dict, path: str = "") -> Outbox:
    """The service's running outbox, from settings; `path` keeps its queues across restarts."""
    lang = settings.get("ALERT_LANG", "en")
    per_minute = settings.get_int("ALERT_MAX_PER_MINUTE", 20)
    return Outbox(senders(known), per_minute, lang, path=path).start()


def test(known: dict, send_by_kind: dict) -> int:
    """Send a test message in every language to every destination. Returns the failures."""
    failures = 0
    for name, dests in sorted(known.items()):
        for kind, address in dests:
            for lang in LANGS:
                text = t("alert.test", lang, channel=name)
                if kind == "log":
                    log.info("TEST -> log:%s %s", address, text)
                elif kind not in send_by_kind:
                    log.warning("TEST not sent to %s:%s: %s comes with #106", kind, address, kind)
                else:
                    try:
                        send_by_kind[kind](address, text)
                        log.info("TEST sent to %s:%s (%s)", kind, address, lang)
                    except SendError as e:
                        log.error("TEST to %s:%s (%s) failed: %s", kind, address, lang, e)
                        failures += 1
    return failures


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if sys.argv[1:] != ["--test"]:
        sys.exit("usage: python -m service_alerting.send --test")
    known = channels.read()
    sys.exit(1 if test(known, senders(known)) else 0)


if __name__ == "__main__":
    main()
