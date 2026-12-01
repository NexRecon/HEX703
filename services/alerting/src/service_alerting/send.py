"""Deliver alerts (#17): Telegram through HEX703's alerting bot, with a rate limit per chat.

Each destination (kind:address from deploy/alert-channels.env) has its own queue. A queue
waits GROUP_SECONDS after its first alert, so a burst (one run of many posts, a large save) is
gathered; more than BURST alerts waiting, or more than the minute has room for (at most
ALERT_MAX_PER_MINUTE per destination; Telegram allows a group about 20), go out together as one
digest message, so nothing floods a chat (#190). A send that fails stays queued and is tried
again (after Telegram's retry_after when it gives one); one Telegram refuses for good (a wrong
chat, a revoked bot token) is kept too, retried every REFUSED_HOLD seconds and logged each
time, until the destination or the token is fixed. A full queue counts further alerts in its
next digest instead of dropping any. `log` destinations are written to the service log. Slack
and email come with #106; until then they are logged with a warning and fail --test. Texts
come from locales/ (ALERT_LANG: en or ar).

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
MAX_QUEUED = 1000  # alerts listed per destination while it cannot be reached; more are counted
GROUP_SECONDS = 30  # a destination's queue gathers this long after its first alert
BURST = 3  # more waiting than this: one digest message
REFUSED_HOLD = 600  # a destination Telegram refuses for good is tried again after this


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
    """retry_after: wait that long before the next try; permanent: retrying soon cannot help
    (an unknown chat, a revoked token): the message is kept, retried after REFUSED_HOLD."""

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
    put(). At most MAX_QUEUED messages are listed per destination; more are counted (`extra`)
    and named in the next digest. `group`: seconds a queue gathers (outbox() uses
    GROUP_SECONDS)."""

    def __init__(self, senders: dict, per_minute: int, lang: str, clock=time.monotonic,
                 path: str = "", known: dict | None = None, group: float = 0):  # fmt: skip
        self.senders, self.per_minute, self.clock, self.group = senders, per_minute, clock, group
        self.since = {}  # (kind, address) -> when its queue last went from empty to waiting
        self.extra = defaultdict(int)  # (kind, address) -> alerts beyond MAX_QUEUED, counted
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
                    self.extra[dest] = int(d.get("extra", 0))
                else:
                    log.warning("%d saved alerts for %s:%s dropped: no longer a destination",
                                len(d["items"]), *dest)  # fmt: skip

    def _save(self) -> None:  # with the lock held
        if self.path:
            data = [{"dest": list(k), "items": v, "extra": self.extra[k]}
                    for k, v in self.queue.items() if v]  # fmt: skip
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
                    if not waiting:
                        self.since[kind, address] = self.clock()
                    if len(waiting) < MAX_QUEUED:
                        waiting.append((text, line))
                    else:  # never dropped: counted in the next digest; the note has it in full
                        self.extra[kind, address] += 1
                        log.warning("queue for %s:%s full: alert counted, not listed: %s", kind,
                                    address, line)  # fmt: skip
            self._save()

    def flush(self) -> None:
        with self.lock:
            dests = [d for d, waiting in self.queue.items() if waiting]
        for dest in dests:
            self._flush_one(dest)

    def _take(self, dest) -> tuple[list, int, int]:
        """With the lock: what may go to `dest` now -> (messages, how many queue items they
        carry, from the front, and how many counted extra). The items stay queued (and saved)
        until they are sent."""
        waiting, now = self.queue[dest], self.clock()
        if (
            not waiting
            or now < self.hold.get(dest, 0)
            or now - self.since.get(dest, 0) < self.group
        ):
            return [], 0, 0
        recent = self.sent[dest]
        while recent and now - recent[0] >= 60:
            recent.popleft()
        room = self.per_minute - len(recent)
        if room <= 0:
            return [], 0, 0
        extra = self.extra[dest]
        if len(waiting) <= min(room, BURST) and not extra:
            return [text for text, _ in waiting], len(waiting), 0
        lines = [line for _, line in waiting]  # a burst: everything waiting in one message
        total = len(lines) + extra
        digest = [each(self.langs, lambda lg: t("alert.digest", lg, n=total)),
                  *lines[:DIGEST_LINES]]  # fmt: skip
        if more := total - min(len(lines), DIGEST_LINES):  # not listed: beyond 15, or counted
            digest.append(each(self.langs, lambda lg: t("alert.digest.more", lg, n=more)))
        return ["\n".join(digest)], len(waiting), extra

    def _flush_one(self, dest) -> None:
        """Only the flush thread calls this, so a destination's front items are its own."""
        with self.lock:
            out, n, extra = self._take(dest)
        kind, address = dest
        digest = len(out) == 1 and (n > 1 or extra > 0)
        done = n  # queue items sent
        for i, text in enumerate(out):
            try:
                self.senders[kind](address, text)
            except Exception as e:  # any failure: keep what is left, never resend what went out
                done, extra = (0 if digest else i), 0
                if getattr(e, "permanent", False):  # kept: a fixed chat or token gets them all
                    log.error("send to %s:%s refused, kept, retried in %d s: check that "
                              "destination and the alert bot token: %s", kind, address,
                              REFUSED_HOLD, e)  # fmt: skip
                    wait = REFUSED_HOLD
                else:
                    log.error("send to %s:%s failed, kept for later: %s", kind, address, e)
                    wait = max(getattr(e, "retry_after", 0), 30)
                with self.lock:
                    self.hold[dest] = self.clock() + wait
                break
            with self.lock:
                self.sent[dest].append(self.clock())
        with self.lock:
            del self.queue[dest][:done]
            self.extra[dest] -= extra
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
    return Outbox(senders(known), per_minute, lang, path=path, known=known,
                  group=GROUP_SECONDS).start()  # fmt: skip


def test(known: dict, send_by_kind: dict, langs=LANGS) -> int:
    """Send a test message in each language to every destination. Returns the failures."""
    failures = 0
    for name, dests in sorted(known.items()):
        for kind, address in dests:
            for lang in langs:
                text = t("alert.test", lang, channel=name)
                if kind == "log":
                    log.info("TEST -> log:%s %s", address, text)
                elif kind not in send_by_kind:  # never a pass: nothing would ever arrive there
                    log.error("TEST not sent to %s:%s: %s comes with #106", kind, address, kind)
                    failures += 1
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
