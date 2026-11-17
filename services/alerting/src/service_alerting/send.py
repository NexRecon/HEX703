"""Deliver alerts (#17): Telegram through HEX703's alerting bot, with a rate limit per chat.

Each destination (kind:address from deploy/alert-channels.env) has its own queue. At most
ALERT_MAX_PER_MINUTE messages go to one destination in any minute (Telegram allows a group
about 20); when more are waiting than the minute has room for, they go out together as one
digest message, so a bulk import that matches a common term cannot flood a chat. A send that
fails stays queued and is tried again (after Telegram's retry_after when it gives one).
`log` destinations are written to the service log. Slack and email come with #106; until then
they are logged with a warning. Texts come from locales/ (ALERT_LANG: en or ar).

Test every configured destination in the ALERT_LANG languages (#17's done check: en,ar):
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


def languages(value) -> tuple[str, ...]:
    """ALERT_LANG: "en", "ar" or "en,ar" (both, in that order, in one message)."""
    langs = tuple(x.strip() for x in (value.split(",") if isinstance(value, str) else value))
    if not langs or any(x not in LANGS for x in langs):
        raise ValueError(f"ALERT_LANG must be one or more of {LANGS}, comma-separated: {value!r}")
    return langs


def each(langs, build) -> str:
    """One text in every language: build(lang) for each, one under the other."""
    return "\n\n".join(build(lang) for lang in langs)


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
                 path: str = "", known: dict | None = None):  # fmt: skip
        self.senders, self.per_minute, self.clock = senders, per_minute, clock
        self.langs = languages(lang)
        self.queue = defaultdict(list)  # (kind, address) -> [(text, line)]
        self.sent = defaultdict(deque)  # (kind, address) -> send times in the last minute
        self.hold = {}  # (kind, address) -> no sending before this time
        self.lock = threading.Lock()
        self.path = Path(path) if path else None
        if self.path and self.path.is_file():
            # only to destinations still configured (`known`, the channels) that can be sent to
            allowed = {d for dests in (known or {}).values() for d in dests}
            for d in json.loads(self.path.read_text()):
                dest = tuple(d["dest"])
                if dest in allowed and dest[0] in self.senders:
                    self.queue[dest] = [tuple(x) for x in d["items"]]
                else:
                    log.warning("%d saved alerts for %s:%s dropped: no longer a destination",
                                len(d["items"]), *dest)  # fmt: skip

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

    def _take(self, dest) -> tuple[list, int]:
        """With the lock: what may go to `dest` now -> (messages, how many queue items they
        carry, from the front). The items stay queued (and saved) until they are sent."""
        waiting, now = self.queue[dest], self.clock()
        if not waiting or now < self.hold.get(dest, 0):
            return [], 0
        recent = self.sent[dest]
        while recent and now - recent[0] >= 60:
            recent.popleft()
        room = self.per_minute - len(recent)
        if room <= 0:
            return [], 0
        if len(waiting) <= room:
            return [text for text, _ in waiting], len(waiting)
        lines = [line for _, line in waiting]  # a burst: everything waiting in one message
        digest = [each(self.langs, lambda lg: t("alert.digest", lg, n=len(lines))),
                  *lines[:DIGEST_LINES]]  # fmt: skip
        if len(lines) > DIGEST_LINES:
            more = len(lines) - DIGEST_LINES
            digest.append(each(self.langs, lambda lg: t("alert.digest.more", lg, n=more)))
        return ["\n".join(digest)], len(waiting)

    def _flush_one(self, dest) -> None:
        """Only the flush thread calls this, so a destination's front items are its own."""
        with self.lock:
            out, n = self._take(dest)
        kind, address = dest
        digest = len(out) == 1 and n > 1
        done = n  # queue items finished (sent, or dropped for good)
        for i, text in enumerate(out):
            try:
                self.senders[kind](address, text)
            except Exception as e:  # any failure: keep what is left, never resend what went out
                if getattr(e, "permanent", False):
                    log.error("send to %s:%s failed for good, %d dropped: %s", kind, address,
                              n if digest else 1, e)  # fmt: skip
                    done = n if digest else i + 1
                else:
                    log.error("send to %s:%s failed, kept for later: %s", kind, address, e)
                    done = 0 if digest else i
                    with self.lock:
                        self.hold[dest] = self.clock() + max(getattr(e, "retry_after", 0), 30)
                break
            with self.lock:
                self.sent[dest].append(self.clock())
        with self.lock:
            del self.queue[dest][:done]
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
    return Outbox(senders(known), per_minute, lang, path=path, known=known).start()


def test(known: dict, send_by_kind: dict, langs=LANGS) -> int:
    """Send a test message in each language to every destination. Returns the failures."""
    failures = 0
    for name, dests in sorted(known.items()):
        for kind, address in dests:
            for lang in langs:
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
    langs = languages(settings.get("ALERT_LANG", "en"))
    sys.exit(1 if test(known, senders(known), langs) else 0)


if __name__ == "__main__":
    main()
