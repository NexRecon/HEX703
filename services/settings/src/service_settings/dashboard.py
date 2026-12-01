"""The Health tab's graphics (#250): SVG and HTML drawn here, no script and no outside asset.
Everything comes from the monitor's health.json (services/alerting health.py, vitals.py). Each
picture has its value in text beside it or under the mouse; colour is never the only sign. A value
the monitor could not read is said to be unknown, never drawn as zero."""

import math
import time
from html import escape

from hex_common.i18n import t

HOUR, DAY, WEEK = 3600, 86400, 168
GAP = 1000  # points come every 300 s (900 s before #250): further apart, nobody looked in between
WARN, HIGH = 75, 90  # percent from which a gauge is said to be high, very high
SHAPE = {"good": (5, 12), "bad": (0, 22), "unknown": (9, 4)}  # a strip's y and height
TOP = 8  # containers drawn; all of them are in the list below
MARKS = {"good": "M8 16.5l5 5 11-12", "bad": "M10 10l12 12M22 10l-12 12",
         "unknown": "M11.5 12a4.5 4.5 0 1 1 6 4.2c-1 .5-1.5 1.2-1.5 2.3M16 23v.4"}  # fmt: skip


def iso(value) -> str:
    """Isolated from the text around it, so a number keeps its order in Arabic."""
    return f"⁨{value}⁩"


def number(value) -> float | None:
    """A number the monitor can mean, else None: never a bool, text, NaN, a negative or an absurd
    one (health.json may hold anything)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if 0 <= value <= 1e15 else None


def waiting_in(nodes) -> float | None:
    """Messages in all the queues; None when one of them is not known."""
    counts = None if nodes is None else [number(n["queue"]) for n in nodes]
    return None if counts is None or None in counts else sum(counts)


def size(value: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit in ("B", "KB") else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def span(seconds: float, lang: str) -> str:
    """12 minutes, 5 hours, 3 days: one unit."""
    for unit, length in (("days", DAY), ("hours", HOUR), ("minutes", 60)):
        if seconds >= 2 * length or unit == "minutes":
            return t(f"dash.span.{unit}", lang, n=iso(int(max(seconds, 0) // length)))
    return ""


def _mark(state: str, cls: str) -> str:
    return (f'<svg class="{cls} {state}" viewBox="0 0 32 32" aria-hidden="true">'
            f'<circle cx="16" cy="16" r="15"/><path d="{MARKS[state]}"/></svg>')  # fmt: skip


def hero(state: str, title: str, text: str) -> str:
    return (f'<section class="hero {state}">{_mark(state, "mark")}<div>'
            f'<div class="hero-title">{escape(title)}</div>'
            f'<div class="hero-text">{escape(text)}</div></div></section>')  # fmt: skip


def gauge(label: str, value: float | None, note: str, lang: str, problem: bool = False) -> str:
    """A three-quarter ring filled to `value` percent; `problem`: the monitor has one open on it."""
    length = 2 * math.pi * 42 * 0.75
    if value is None:
        cls, shown, filled = "unknown", "?", 0.0
        word = t("settings.health.part.unknown", lang)
    else:
        value = round(min(max(value, 0.0), 100.0))
        cls = "bad" if problem or value >= HIGH else "warn" if value >= WARN else "good"
        shown, filled = f"{value}%", length * value / 100
        word = t(f"dash.gauge.{cls}", lang)
    arc = 'cx="50" cy="50" r="42" transform="rotate(135 50 50)"'
    fill = f'<circle class="fill" {arc} stroke-dasharray="{filled:.1f} 999"/>' if filled else ""
    said = escape(f"{label}: {shown}")
    return (f'<div class="card gauge {cls}"><svg viewBox="0 0 100 92" role="img" '
            f'aria-label="{said}">'
            f'<circle class="track" {arc} stroke-dasharray="{length:.1f} 999"/>{fill}'
            f'<text x="50" y="57">{escape(shown)}</text></svg>'
            f'<div class="tile-label">{escape(label)}</div>'
            f'<div class="gauge-word">{escape(word)}</div>'
            f'<div class="hint">{escape(note)}</div></div>')  # fmt: skip


def tile(label: str, value: str, note: str, state: str = "") -> str:
    mark = _mark(state, "small-mark") if state else ""
    return (f'<div class="card tile {state}"><div class="tile-label">{mark}{escape(label)}</div>'
            f'<div class="tile-value">{escape(value)}</div>'
            f'<div class="hint">{escape(note)}</div></div>')  # fmt: skip


def runs(points: list[tuple], now: float) -> list[list[tuple]]:
    """The points of the last day in unbroken pieces: a value not read, or a gap, ends one."""
    out, run, before = [], [], None
    for at, value in points:
        if value is None or (before is not None and at - before > GAP):
            out, run = [*out, run], []
        if value is not None:
            run.append((at, value))
        before = at
    return [r for r in [*out, run] if r]


def top_of(values: list[float], percent: bool) -> float:
    """The top of a chart's axis: 100 for a percentage, else a round number above the most."""
    if percent:
        return 100.0
    most = max([*values, 1.0])
    step = 10 ** math.floor(math.log10(most))
    return next(float(step * k) for k in (1, 2, 5, 10, 20) if step * k >= most)


def chart(label: str, points: list[tuple], current: float | None, now: float, lang: str,
          percent: bool) -> str:  # fmt: skip
    """The last 24 hours as an area, with what it is at the last check and the most it was."""
    w, h, bottom = 520.0, 150.0, 20.0
    points = [(at, v) for at, v in points if now - DAY <= at <= now]
    known = [v for _, v in points if v is not None]
    known += [current] if current is not None else []
    top = top_of(known, percent)
    left = 13.0 + 7 * len(f"{top:,.0f}")  # the widest label fits

    def x(at: float) -> float:
        return left + (w - left - 8) * (1 - (now - at) / DAY)

    def y(value: float) -> float:
        return 8 + (h - bottom - 8) * (1 - min(max(value, 0.0), top) / top)

    grid = "".join(
        f'<line class="grid" x1="{left}" x2="{w - 8}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
        f'<text class="axis end" x="{left - 6}" y="{y(v) + 3.5:.1f}">{v:,.0f}</text>'
        for v in (0.0, top / 2, top) if percent or v == int(v))  # fmt: skip
    first = now - now % (6 * HOUR)
    ticks = ""
    for at in (first - k * 6 * HOUR for k in range(4)):
        if now - DAY + HOUR < at < now - HOUR / 2:
            hour = time.strftime("%H:%M", time.gmtime(at))
            ticks += f'<text class="axis" x="{x(at):.1f}" y="{h - 4}">{hour}</text>'
    body = ""
    for run in runs(points, now):
        line = " ".join(f"{x(at):.1f},{y(v):.1f}" for at, v in run)
        if len(run) > 1:
            body += (f'<polygon class="area" points="{x(run[0][0]):.1f},{y(0):.1f} {line} '
                     f'{x(run[-1][0]):.1f},{y(0):.1f}"/>')  # fmt: skip
        body += f'<polyline class="line" points="{line if len(run) > 1 else f"{line} {line}"}"/>'
    if points and points[-1][1] is not None:
        at, v = points[-1]
        body += f'<circle class="end" cx="{x(at):.1f}" cy="{y(v):.1f}" r="4"/>'
    unit = "%" if percent else ""
    bands, half = "", HOUR / 2
    for k in range(48):  # what each half hour was, under the mouse
        start = now - DAY + k * half
        inside = [v for at, v in points if start <= at < start + half and v is not None]
        what = (f"{min(inside):,.0f}{unit} - {max(inside):,.0f}{unit}" if inside
                else t("settings.health.part.unknown", lang))  # fmt: skip
        when = time.strftime("%H:%M", time.gmtime(start))
        tip = escape(f"{when} UTC  {what}")
        bands += (f'<rect class="band" x="{x(start):.1f}" y="0" height="{h - bottom}" '
                  f'width="{(w - left - 8) / 48:.2f}"><title>{tip}</title></rect>')  # fmt: skip
    unknown = t("settings.health.part.unknown", lang)
    now_text = unknown if current is None else f"{current:,.0f}{unit}"
    most = f"{max(known):,.0f}{unit}" if known else "?"
    text = t("dash.chart.most", lang, n=iso(most))
    said = escape(f"{label}: {now_text}. {text}")
    return (f'<figure class="card chart"><figcaption><span class="tile-label">{escape(label)}'
            f'</span><span class="chart-now">{escape(iso(now_text))}</span>'
            f'<span class="hint">{escape(text)}</span></figcaption>'
            f'<svg viewBox="0 0 {w:.0f} {h:.0f}" role="img" aria-label="{said}">'
            f"{grid}{ticks}{body}{bands}</svg></figure>")  # fmt: skip


def week(groups: list[tuple[str, str]], hours: list, now: float, lang: str) -> str:
    """For each group one strip of the last 7 days: an hour is good, bad, or was not watched."""
    end = now - now % HOUR
    bad = {}
    for hour in hours:
        if (at := number(hour["at"])) is not None:
            bad[int(at)] = set(hour["bad"])
    starts = [int(end) - (WEEK - 1 - k) * HOUR for k in range(WEEK)]
    cell, rows = 1000 / WEEK, ""
    for key, label in groups:
        states = ["unknown" if at not in bad else "bad" if key in bad[at] else "good"
                  for at in starts]  # fmt: skip
        rects, k = "", 0
        while k < WEEK:
            n = k
            while n < WEEK and states[n] == states[k]:
                n += 1
            fmt = "%a %d %b %H:%M"
            since, until = (time.strftime(fmt, time.gmtime(x)) for x in
                            (starts[k], starts[n - 1] + HOUR))  # fmt: skip
            word = t(f"dash.week.{states[k]}", lang)
            y, high = SHAPE[states[k]]
            rects += (f'<rect class="{states[k]}" x="{k * cell + 1:.2f}" y="{y}" height="{high}" '
                      f'rx="2" width="{max((n - k) * cell - 2, 1.5):.2f}"><title>'
                      f'{escape(f"{since} - {until} UTC  {word}")}</title></rect>')  # fmt: skip
            k = n
        seen = [s for s in states if s != "unknown"]
        share = f"{100 * seen.count('good') / len(seen):.1f}%" if seen else "?"
        ok = escape(t("dash.week.share", lang, n=iso(share)))
        lost = escape(t("dash.week.lost", lang, n=iso(seen.count("bad"))))
        rows += (f'<div class="strip"><span class="strip-name">{escape(label)}</span>'
                 f'<svg viewBox="0 0 1000 22" preserveAspectRatio="none" role="img" '
                 f'aria-label="{escape(label)}: {ok}, {lost}">{rects}</svg>'
                 f'<span class="hint" title="{lost}">{ok}</span></div>')  # fmt: skip
    days, first = "", starts[0] + (DAY - starts[0] % DAY) % DAY
    for at in range(first, int(end) + 1, DAY):  # each midnight
        where = 100 * (at - starts[0]) / (WEEK * HOUR)
        name = time.strftime("%a %d", time.gmtime(at))
        days += f'<span style="left:{where:.2f}%">{escape(name)}</span>'
    legend = ""
    for state in ("good", "bad", "unknown"):
        word = escape(t(f"dash.week.{state}", lang))
        legend += f'<span class="key"><i class="{state}"></i>{word}</span>'
    return (f'<section class="card"><h2>{escape(t("dash.week.title", lang))}</h2>'
            f'<div class="legend">{legend}</div>{rows}'
            f'<div class="strip days"><span></span><div class="day-names" dir="ltr">{days}</div>'
            "<span></span></div></section>")  # fmt: skip


def bars(title: str, rows: list[tuple[str, float, str]], total: float, lang: str) -> str:
    """The largest few as horizontal bars, longest first; `total` is the full width."""
    rows = sorted(rows, key=lambda r: -r[1])[:TOP]
    if not rows:
        body = f'<p class="hint">{escape(t("settings.health.unknown", lang))}</p>'
    else:
        body = ""
        for name, value, shown in rows:
            wide = min(max(100 * value / total, 0.5), 100)
            body += (f'<div class="bar-row"><span class="bar-name">{escape(iso(name))}</span>'
                     f'<span class="bar"><i style="width:{wide:.1f}%"></i></span>'
                     f'<span class="bar-value">{escape(iso(shown))}</span></div>')  # fmt: skip
    return f'<section class="card bars"><h2>{escape(title)}</h2>{body}</section>'


def short(names: list[str], project: str = "hex703-") -> dict[str, str]:
    """hex703-redis-1 -> redis; the number stays when there are several (worker-1, worker-2)."""
    out = {n: n.removeprefix(project) for n in names}
    bare = {n: v[:-2] if v[-2:-1] == "-" and v[-1:].isdigit() else v for n, v in out.items()}
    several = list(bare.values())
    return {n: bare[n] if several.count(bare[n]) == 1 else v for n, v in out.items()}


def gauges(parts: dict, keys: set, lang: str, stale: bool) -> str:
    host = {} if stale else parts.get("host") or {}
    cpu, mem, total = (number(host.get(k)) for k in ("cpu", "mem", "mem_total"))
    load, up = number(host.get("load")), number(host.get("up"))
    disk = None if stale else number(parts.get("disk"))
    load_note = t("dash.gauge.load", lang, n=iso(f"{load:.1f}")) if load is not None else ""
    up_note = t("dash.gauge.up", lang, n=span(up, lang)) if up is not None else ""
    mem_note = t("dash.gauge.of", lang, n=iso(size(total))) if total else ""
    return ('<div class="gauges">'
            + gauge(t("dash.cpu", lang), cpu, load_note, lang)
            + gauge(t("dash.mem", lang), mem, mem_note, lang)
            + gauge(t("dash.disk", lang), disk, up_note, lang, "elastic:disk" in keys)
            + "</div>")  # fmt: skip


def tiles(parts: dict, keys: set, now: float, lang: str, stale: bool) -> str:
    unknown = t("settings.health.part.unknown", lang)
    last, value, note, state = parts.get("backup") or {}, unknown, "", "unknown"
    at, took, kept = (number(last.get(k)) for k in ("at", "seconds", "kept"))
    if at is not None and at > now + HOUR:  # not yet: a clock was wrong
        state = "bad" if "backup" in keys else "unknown"
    elif at is not None:  # a fact of the past: also true when the monitor has stopped
        value = t("dash.ago", lang, n=span(now - at, lang))
        state = "bad" if "backup" in keys else "unknown" if stale else "good"
        facts = []
        if (n := number(last.get("bytes"))) is not None:
            facts.append(iso(size(n)))
        if took is not None:
            facts.append(t("dash.backup.took", lang, n=span(took, lang)))
        if kept is not None:
            facts.append(t("dash.backup.kept", lang, n=iso(int(kept))))
        note = " · ".join(facts)
    elif "backup" in keys:
        state = "bad"
    out = tile(t("settings.health.group.backup", lang), value, note, state)
    waiting = None if stale else number(parts.get("waiting"))
    state = "unknown" if waiting is None else "bad" if "outbox" in keys else "good"
    shown = unknown if waiting is None else iso(int(waiting))
    out += tile(t("settings.health.group.alerts", lang), shown, t("dash.waiting.note", lang), state)
    nodes = None if stale else parts.get("connectors")
    queue = waiting_in(nodes)
    bad = any(k.startswith("queue:") for k in keys)
    shown = unknown if queue is None else iso(f"{queue:,.0f}")
    out += tile(t("settings.health.group.queues", lang), shown, t("dash.queue.note", lang),
                "unknown" if queue is None else "bad" if bad else "good")  # fmt: skip
    found = None if stale else parts.get("containers")
    up = None if found is None else sum(c["state"] == "running" for c in found)
    down = any(k.startswith("container:") for k in keys)
    out += tile(t("settings.health.group.containers", lang),
                unknown if found is None else iso(f"{up} / {len(found)}"),
                t("dash.containers.note", lang),
                "unknown" if found is None else "bad" if down else "good")  # fmt: skip
    return f'<div class="tiles">{out}</div>'


def charts(history: list, parts: dict, now: float, lang: str, stale: bool) -> str:
    host = parts.get("host") or {}
    nodes = parts.get("connectors")
    queue = waiting_in(nodes)
    current = {"cpu": number(host.get("cpu")), "mem": number(host.get("mem")),
               "disk": number(parts.get("disk")), "queue": queue}  # fmt: skip
    out = ""
    for key, value in current.items():
        points = [(p["at"], number(p.get(key))) for p in history if number(p["at"]) is not None]
        out += chart(t(f"dash.{key}", lang), points, None if stale else value, now, lang,
                     key != "queue")  # fmt: skip
    return (f'<h2 class="after">{escape(t("settings.health.history", lang))}</h2>'
            f'<div class="charts">{out}</div>')  # fmt: skip


def usage(parts: dict, lang: str, stale: bool) -> str:
    found = [] if stale else parts.get("containers") or []
    name = short([c["name"] for c in found])
    mems = [(name[c["name"]], number(c.get("mem"))) for c in found]
    cpus = [(name[c["name"]], number(c.get("cpu"))) for c in found]
    mems = [(n, v, size(v)) for n, v in mems if v is not None]
    cpus = [(n, v, f"{v:.1f}%") for n, v in cpus if v is not None]
    most = max([v for _, v, _ in mems], default=0.0) or 1.0
    busiest = max([v for _, v, _ in cpus], default=0.0)
    left = bars(t("dash.top.mem", lang), mems, most, lang)
    right = bars(t("dash.top.cpu", lang), cpus, max(busiest, 5.0), lang)
    return f'<div class="pair">{left}{right}</div>'
