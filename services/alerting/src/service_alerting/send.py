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

import logging
import sys
import threading
import time
from collections import defaultdict, deque

import requests

from hex_common import settings
from hex_common.i18n import LANGS, t
from service_alerting import channels

log = logging.getLogger("service_alerting.send")

LIMIT = 4096  # Telegram's longest message
DIGEST_LINES = 15  # alerts listed by name in a digest; the rest are counted


class SendError(Exception):
    def __init__(self, message: str, retry_after: float = 0):
        super().__init__(message)
        self.retry_after = retry_after


def telegram(token: str, session=None):
    """-> send(chat_id, text). Errors never carry the URL: it holds the bot token."""
    session = session or requests.Session()
    url = f"https://api.telegram.org/bot{token}/sendMessage"

    def send(chat_id: str, text: str) -> None:
        body = {"chat_id": chat_id, "text": text[:LIMIT], "disable_web_page_preview": True}
        try:
            answer = session.post(url, json=body, timeout=30).json()
        except Exception as e:  # requests' message includes the URL, so only its type
            raise SendError(f"Telegram not reached ({type(e).__name__})") from None
        if not answer.get("ok"):
            retry = (answer.get("parameters") or {}).get("retry_after", 0)
            raise SendError(f"Telegram refused: {answer.get('description')}", retry)

    return send


def senders(known: dict) -> dict:
    """kind -> send(address, text); reads the bot token only if a chat is configured."""
    if any(kind == "telegram" for dests in known.values() for kind, _ in dests):
        return {"telegram": telegram(settings.secret("TELEGRAM_BOT_TOKEN"))}
    return {}


class Outbox:
    """Queues per destination; flush() sends what each destination's rate allows."""

    def __init__(self, senders: dict, per_minute: int, lang: str, clock=time.monotonic):
        self.senders, self.per_minute, self.lang, self.clock = senders, per_minute, lang, clock
        self.queue = defaultdict(list)  # (kind, address) -> [(text, line)]
        self.sent = defaultdict(deque)  # (kind, address) -> send times in the last minute
        self.hold = {}  # (kind, address) -> no sending before this time
        self.lock = threading.Lock()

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
                    self.queue[kind, address].append((text, line))

    def flush(self) -> None:
        with self.lock:
            for dest, waiting in self.queue.items():
                if waiting:
                    self._flush_one(dest, waiting)

    def _flush_one(self, dest, waiting: list) -> None:
        now = self.clock()
        if now < self.hold.get(dest, 0):
            return
        recent = self.sent[dest]
        while recent and now - recent[0] >= 60:
            recent.popleft()
        room = self.per_minute - len(recent)
        if room <= 0:
            return
        if len(waiting) <= room:
            out = [text for text, _ in waiting]
        else:  # a burst: everything waiting in one message
            lines = [line for _, line in waiting]
            digest = [t("alert.digest", self.lang, n=len(lines)), *lines[:DIGEST_LINES]]
            if len(lines) > DIGEST_LINES:
                digest.append(t("alert.digest.more", self.lang, n=len(lines) - DIGEST_LINES))
            out = ["\n".join(digest)]
        kind, address = dest
        for i, text in enumerate(out):
            try:
                self.senders[kind](address, text)
            except SendError as e:
                log.error("send to %s:%s failed, kept for later: %s", kind, address, e)
                self.hold[dest] = now + max(e.retry_after, 30)
                if len(out) == len(waiting):
                    del waiting[:i]  # the ones before it went out
                return  # a failed digest keeps everything queued
            recent.append(now)
        waiting.clear()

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


def outbox(known: dict) -> Outbox:
    """The service's running outbox, from settings."""
    lang = settings.get("ALERT_LANG", "en")
    return Outbox(senders(known), settings.get_int("ALERT_MAX_PER_MINUTE", 20), lang).start()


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
