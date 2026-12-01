"""Watch OpenCTI's live stream and raise alerts by the watchlist rules (#16). Setup: README.md.

OPENCTI_TOKEN_FILE=... uv run python -m service_alerting
"""

import json
import logging
import os
import time
from pathlib import Path

import pycti
import requests

from hex_common import heartbeat, settings, watchlist
from hex_common.i18n import t as text_for
from service_alerting import channels, lookback, record, rules, send, stream

log = logging.getLogger("service_alerting")
BEAT = 60  # overdue two of these plus heartbeat.GRACE after the stream was last read (#242)
NOTE_TRIES = 3  # an alert waits for its OpenCTI note this many tries, then goes out without it


class State:
    """Last stream event handled and the alerts already raised, in one JSON file.

    shortcut: `raised` only grows (alerts are rare); prune old keys if it ever gets large."""

    def __init__(self, path: Path):
        self.path = path
        data = json.loads(path.read_text()) if path.is_file() else {}
        self.last_event: str | None = data.get("last_event")
        self.raised: set[str] = set(data.get("raised", []))
        self.checked: set[str] = set(data.get("checked", []))  # terms already looked back (#98)

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        data = {"last_event": self.last_event, "raised": sorted(self.raised),
                "checked": sorted(self.checked)}  # fmt: skip
        tmp.write_text(json.dumps(data))
        os.replace(tmp, self.path)


def handle(event: tuple, terms, known: dict, state: State, deliver) -> int:
    """One stream event: deliver the alerts it raises, each once. Returns how many."""
    event_id, kind, data = event
    sent = 0
    if kind == "create" and isinstance(data.get("data"), dict):
        for a in rules.alerts(data["data"], terms):
            if a.key in state.raised:
                continue
            for name in a.channels:
                if name not in known:
                    log.warning(
                        "term %s: alert:%s names no ALERT_CHANNEL_%s", a.term, name, name.upper()
                    )
            deliver(a, {n: known[n] for n in a.channels if n in known})
            state.raised.add(a.key)
            sent += 1
    if event_id:
        state.last_event = event_id
    return sent


def look_back(client, terms, known: dict, state: State, deliver, days: int, cap: int) -> int:
    """For alerting terms not checked before, alert on stored objects naming them (#98).
    At most `cap` per term; each term is looked back once, also across restarts."""
    sent = 0
    for t in terms:
        if not t.alerts or lookback.key(t) in state.checked:
            continue
        try:
            found, searched = lookback.stored_alerts(client, t, days)
        except Exception as e:  # one failing term must not hold up live alerts; retried next read
            log.error(
                "look-back for %s failed: %s: %s", f"{t.kind} '{t.value}'", type(e).__name__, e
            )
            continue
        new = [a for a in found if a.key not in state.raised]
        for a in new[:cap]:
            deliver(a, {n: known[n] for n in a.channels if n in known}, stored=True)
            state.raised.add(a.key)
        if len(new) > cap:
            log.warning("term %s: %d more stored objects match, not sent (ALERT_BACKFILL_MAX=%d)",
                        f"{t.kind} '{t.value}'", len(new) - cap, cap)  # fmt: skip
        if searched > lookback.PAGE:
            log.warning("term %s: only the newest %d of %d search hits were checked",
                        f"{t.kind} '{t.value}'", lookback.PAGE, searched)  # fmt: skip
        state.checked.add(lookback.key(t))
        state.save()  # per term: a failure on a later term cannot resend this one's alerts
        sent += min(len(new), cap)
    return sent


class NoteNotStored(RuntimeError):
    """The alert's OpenCTI note was not stored: it is held back and its event retried."""


def delivery(base_url: str, box, langs, api, codes):
    """deliver(alert, destinations, stored) (#17): the alert in full as an OpenCTI note under a
    new code (record.py), and only the code, severity and term kind to its channels; texts in
    each of the ALERT_LANG languages."""
    langs = send.languages(langs)
    tries: dict[str, int] = {}  # alert key -> note tries that failed

    def deliver(alert: rules.Alert, destinations: dict, stored: bool = False) -> None:
        code = codes.next(alert.severity)
        link = f"{base_url}/dashboard/id/{alert.object_id}"
        log.info(
            "ALERT %s%s %s matched %s %r (score %s) %s -> %s",
            code, " [stored data]" if stored else "", alert.term, alert.object_type,
            alert.object_name, alert.score, link, destinations or "no destination",
        )  # fmt: skip

        def say(key: str, lang: str) -> str:
            values = {"term": alert.term, "type": alert.object_type, "name": alert.object_name,
                      "score": "-" if alert.score is None else alert.score, "link": link,
                      "code": code, "severity": text_for(f"alert.sev.{alert.severity}", lang),
                      "kind": text_for(f"report.kind.{alert.kind}", lang)}  # fmt: skip
            return text_for(key, lang, **values)

        body = "alert.note.stored" if stored else "alert.note.new"
        if alert.victim:  # a ransomware victim post (#70): said first, in every language
            content = send.each(
                langs, lambda lg: say("alert.note.victim", lg) + "\n\n" + say(body, lg)
            )
        else:
            content = send.each(langs, lambda lg: say(body, lg))
        try:
            n = record.note(code, alert.severity, say("alert.note.abstract", langs[0]), content,
                            [alert.stix_id], alert.markings)  # fmt: skip
        except Exception as e:  # built here from the alert's data: a retry cannot help
            log.error("alert %s: no note (its data): %s: %s", code, type(e).__name__, e)
            n = None
        if n is not None:
            try:
                why = "" if record.post(api, n) else "OpenCTI did not take it"
            except Exception as e:
                why = f"{type(e).__name__}: {e}"
            if why:  # nothing sent or marked raised: the stream event is retried (#190)...
                tries[alert.key] = tries.get(alert.key, 0) + 1
                if tries[alert.key] < NOTE_TRIES:
                    log.error("alert %s: note not stored in OpenCTI (%s), not sent, retried (%d "
                              "of %d)", code, why, tries[alert.key], NOTE_TRIES)  # fmt: skip
                    raise NoteNotStored(why)
                # ...but a note OpenCTI refuses every time must not stall the stream
                log.error("alert %s: sent without its OpenCTI note after %d tries (%s)", code,
                          NOTE_TRIES, why)  # fmt: skip
            tries.pop(alert.key, None)
        short = "alert.short.victim" if alert.victim else "alert.short"
        box.put(destinations, send.each(langs, lambda lg: say(short, lg)),
                say("alert.line", langs[0]))  # fmt: skip

    return deliver


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("api", "worker"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    url = settings.get("OPENCTI_URL", "http://127.0.0.1:8080")
    token = settings.secret("OPENCTI_TOKEN")
    api = pycti.OpenCTIApiClient(url, token, log_level="error")
    known = channels.read()
    log.info("channels: %s", ", ".join(sorted(known)) or "none configured")
    state = State(Path(settings.get("ALERT_STATE_FILE", "alerting-state.json")))
    refresh = settings.get_int("ALERT_WATCHLIST_REFRESH_SECONDS", 60)
    box = send.outbox(known, settings.get("ALERT_OUTBOX_FILE", ""))  # unsent alerts survive
    codes = record.Codes(settings.get("ALERT_CODES_FILE", "alerting-codes.json"))
    deliver = delivery(settings.get("ALERT_OPENCTI_BASE_URL", url), box, box.langs, api, codes)
    days = settings.get_int("ALERT_BACKFILL_DAYS", 30)
    cap = settings.get_int("ALERT_BACKFILL_MAX", 20)

    span = days  # look-back days; wider after a trimmed stream until every term is done (#223)

    def read_terms():
        nonlocal span
        terms = watchlist.read(api)
        look_back(api, terms, known, state, deliver, span, cap)
        state.save()  # the terms looked back, and their alerts, are kept at once
        if all(lookback.key(t) in state.checked for t in terms if t.alerts):
            span = days  # a term that failed is retried over the same wider span
        return terms, time.monotonic()

    session = requests.Session()
    heartbeat.start(BEAT)
    while True:
        try:
            stream_id = stream.find(api)
            if not stream_id:
                log.error(
                    "no live stream named %r for this user (README.md, Setup)", stream.STREAM_NAME
                )
                time.sleep(60)
                continue
            terms, read_at = read_terms()
            saved_at = time.monotonic()
            for event in stream.events(
                stream.connect(session, url, stream_id, token, state.last_event)
            ):
                if time.monotonic() - read_at > refresh:  # rule changes apply without a restart
                    terms, read_at = read_terms()
                if event[1] == "connected" and (first := stream.gap(state.last_event, event[2])):
                    # the events missed while down were trimmed: find their alerts in stored data
                    span = max(days, stream.days_since(state.last_event, time.time()))
                    log.error("stream: OpenCTI no longer holds the events after %s (its stream "
                              "starts at %s); looking back %d days for every alerting term",
                              state.last_event, first, span)  # fmt: skip
                    state.checked.clear()
                    terms, read_at = read_terms()
                # save at once after an alert (raised-once), else at most every 10 s
                if handle(event, terms, known, state, deliver) or time.monotonic() - saved_at > 10:
                    state.save()
                    heartbeat.beat(BEAT)  # a quiet stream too: OpenCTI sends heartbeat events
                    saved_at = time.monotonic()
        except Exception as e:  # stream dropped or OpenCTI restarting: resume from last event
            log.error("stream: %s: %s; reconnecting in 15 s", type(e).__name__, e)
            time.sleep(15)


if __name__ == "__main__":
    main()
