"""A LeakRadar alert (a notification run) -> STIX 2.1: one Report per run (#11).

Field names come from LeakRadar's API spec (docs.leakradar.io/openapi.json, 1.0.0) and were
checked against a free read of our account (field names only):
  run:  id, sent_at, notification_type, dataset, notification_value (domain/email monitors),
        notification_filters.q (raw/advanced monitors keep their search term there),
        notification_label, new_leaks_count, unlocked_count, points_spent
  item: raw files: item_type, container_id, entry_path, seq, ingested_at
        leaks (LeakDetails): username_masked, url, added_at, password_strength, password...
        dark web (DarkWebItem): title, author, target, source_name, published_at, source_ref,
                                content (checked on a live search, #139)

Only the fields in ITEM_FIELDS are read from an alert's item, so a credential result brings no
password and no full username. A dark web post is stored as found, passwords included, and so are
the logins an admin unlocked and saved (D13, #203). Only a Report's name is masked (redact.py):
alerts and logs show names. Every object is TLP:AMBER, and forum text
cannot render in OpenCTI (md_safe). Each dark web line links to the settings reveal page (#145).
Each Report carries the same text twice: the description in markdown, and the content in HTML,
the only field OpenCTI's PDF export prints (#181).

The Report id comes from its name (run id + monitored term) and send time, so importing the
same run again updates the same Report; the observable's id comes from its value.
"""

import html
import re
import urllib.parse
import zlib
from datetime import UTC, datetime, timedelta

import pycti
import stix2

from connector_leakradar.redact import redact

AUTHOR = stix2.Identity(
    id=pycti.Identity.generate_id("LeakRadar", "organization"),
    name="LeakRadar",
    identity_class="organization",
)
LABEL = "leakradar"
DARK_WEB = "dark-web"  # second label on dark web findings, so they can be listed alone (#151)
MAX_LINES = 50  # results listed in the description; the rest are counted
SNIPPET = 300  # characters of a dark web post shown in its line
AMBER = [stix2.TLP_AMBER.id]  # leak findings name our own assets: not for sharing outside

# item_type -> the only fields read from such an item, in display order
ITEM_FIELDS = {
    "raw": ("entry_path", "container_id", "seq", "ingested_at"),
    "leak": ("username_masked", "url", "added_at", "password_strength"),
    "dark_web": (
        "title",
        "author",
        "target",
        "source_name",
        "published_at",
        "source_ref",
        "content",
    ),
}
_DOMAIN = re.compile(r"(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def monitored(run: dict) -> str:
    """The term the alert fired for: the monitor's value, or a raw monitor's search term."""
    filters = run.get("notification_filters")
    q = filters.get("q") if isinstance(filters, dict) else None
    return str(run.get("notification_value") or q or "").strip()


def observable(value: str):
    """The monitored term as an observable: e-mail, domain, or free text."""
    if "@" in value and " " not in value:
        return stix2.EmailAddress(value=value.lower(), object_marking_refs=AMBER)
    if _DOMAIN.fullmatch(value.lower()):
        return stix2.DomainName(value=value.lower(), object_marking_refs=AMBER)
    return pycti.CustomObservableText(value=value, object_marking_refs=AMBER)


def kind(item: dict) -> str:
    """raw, leak or dark_web: LeakRadar's item_type when given, else told by its fields."""
    if item.get("item_type") in ITEM_FIELDS:
        return item["item_type"]
    return "raw" if "entry_path" in item else "dark_web" if "title" in item else "leak"


def bare_url(url: str) -> str:
    """Scheme, host and path only: a leaked URL can carry user:password@ or ?user=...#token.
    Other text keeps no login before an @ and nothing after ? or #; it never raises.
    Characters that could make a link, image or HTML in markdown are percent-encoded."""
    url = str(url).strip()
    try:
        if not re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", url):
            raise ValueError("no scheme")
        parts = urllib.parse.urlsplit(url)
        bare = urllib.parse.urlunsplit((parts.scheme, parts.hostname or "", parts.path, "", ""))
    except ValueError:  # malformed, or forum text such as "[Telegram] name"
        rest = re.sub(r"^([A-Za-z][A-Za-z0-9+.-]*:)?/+", "", url)
        if re.fullmatch(r"[^\s:@]+(:\d+)?", re.split(r"[/?#]", rest)[0]):  # a host comes first
            bare = re.split(r"[?#]", url)[0]
        else:  # credentials first, or not a URL
            bare = re.split(r"[?#&]", url.rpartition("@")[2])[0]
    return re.sub(r"[\\`*\[\]<>!\s]", lambda m: urllib.parse.quote(m[0], safe=""), bare)


def md_safe(text: str) -> str:
    """Forum text shown as text in OpenCTI's markdown: no image (an image a post links to would be
    fetched by the analyst's browser and tell the poster who reads it), no link, no HTML. An _ after
    a letter or digit can never start emphasis and stays, so first_last@ still matches (#201)."""
    return re.sub(r"([^\W_]_+)|([\\`*_\[\]<>!])", lambda m: m[1] or "\\" + m[2], text)


def md_exact(value: str) -> str:
    """A value (a password) an analyst can copy exactly: a code span, so no markup applies. One
    with characters that are invisible or collapse on screen is shown with codes, and says so."""
    value, note = _exact(value)
    fence = "`" * (max((len(m) for m in re.findall("`+", value)), default=0) + 1)
    pad = " " if "`" in value else ""
    return f"{fence}{pad}{value}{pad}{fence}{note}"


def _exact(value: str) -> tuple[str, str]:
    if value.isprintable() and "  " not in value and value == value.strip():
        return value, ""
    return "".join(_code(c) for c in value), " (special characters shown as codes)"


def _html(text) -> str:
    """Any text as HTML text, its line breaks kept: no tag, image or link of its own."""
    text = html.escape(str(text)).replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\n", "<br/>")


def _html_fields(fields: dict[str, str]) -> str:
    return "<br/>".join(f"<strong>{_html(k)}:</strong> {_html(v)}" for k, v in fields.items())


def _code(c: str) -> str:
    if c.isprintable() and c not in " \\":
        return c
    return f"\\u{{{ord(c):x}}}"


def _plain(item_kind: str, field: str, value):
    if field in ("url", "source_ref"):
        return bare_url(value)
    if item_kind != "dark_web":
        return value  # leak and raw fields are structured and already safe
    text = " ".join(str(value).split())
    if field == "content" and len(text) > SNIPPET:
        text = text[: SNIPPET - 1].rstrip() + "…"
    return text


def _shown(item_kind: str, field: str, value):
    """A field as markdown; URLs, leak and raw fields are safe as they are."""
    value = _plain(item_kind, field, value)
    return value if item_kind != "dark_web" or field == "source_ref" else md_safe(value)


# dark web field -> its name in a Report (#159)
DARK_WEB_NAMES = {"author": "author", "target": "target", "source_name": "forum",
                  "published_at": "published", "source_ref": "link", "content": "text"}  # fmt: skip


def line(item: dict, reveal: str = "") -> str:
    """One result. Raw-file and credential results: one line. A dark web post: a block, its
    title in bold, then one field per line (#159), then a link to the reveal page at `reveal`."""
    k = kind(item)
    shown = {f: _shown(k, f, item[f]) for f in ITEM_FIELDS[k] if item.get(f) not in (None, "")}
    if k != "dark_web":
        return "- " + ", ".join(f"{f}: {v}" for f, v in shown.items())
    rows = [f"- **{shown.pop('title', 'untitled post')}**"]
    rows += [f"  - {DARK_WEB_NAMES[f]}: {v}" for f, v in shown.items()]
    if reveal and item.get("id"):
        rows.append(f"  - [full post]({reveal}?id={urllib.parse.quote(str(item['id']), safe='')})")
    return "\n".join(rows)


def _html_line(item: dict) -> str:
    """line() for the PDF, without the link to the reveal page."""
    k = kind(item)
    shown = {f: _plain(k, f, item[f]) for f in ITEM_FIELDS[k] if item.get(f) not in (None, "")}
    if k != "dark_web":
        return f"<li>{_html(', '.join(f'{f}: {v}' for f, v in shown.items()))}</li>"
    title = _html(shown.pop("title", "untitled post"))
    fields = _html_fields({DARK_WEB_NAMES[f]: v for f, v in shown.items()})
    return f"<li><strong>{title}</strong><br/>{fields}</li>"


def report(run: dict, items: list[dict], reveal: str = "") -> list:
    """[observable, post Reports..., Report] for one run; the Report contains the observable and
    each dark web post's own Report (#174)."""
    value = monitored(run) or run.get("notification_label") or "unknown monitor"
    obs = observable(value)
    shown = [line(i, reveal) for i in items[:MAX_LINES]]
    pdf = [_html_line(i) for i in items[:MAX_LINES]]
    if len(items) > MAX_LINES:
        shown.append(f"- and {len(items) - MAX_LINES} more")
        pdf.append(f"<li>and {len(items) - MAX_LINES} more</li>")
    head = [
        f"LeakRadar alert for '{value}' ({run.get('notification_type')} monitor, "
        f"dataset {run.get('dataset')}), sent {run['sent_at']}.",
        f"{run.get('new_leaks_count', 0)} new results, {run.get('unlocked_count', 0)} "
        f"unlocked, {run.get('points_spent', 0)} points spent.",
        "",
        "Results (where they were found; locked results carry no content):",
    ]
    description = "\n".join([*head, *shown])
    content = f"<p>{_html(chr(10).join(head))}</p><ul>{''.join(pdf)}</ul>"
    name = f"LeakRadar alert {run['id']}: {value}"
    dark = run.get("dataset") == "dark_web" or any(kind(i) == "dark_web" for i in items)
    posts = [
        post_report(i, [obs.id], reveal) for i in items if kind(i) == "dark_web" and i.get("id")
    ]
    return [
        obs,
        *posts,
        stix2.Report(
            id=pycti.Report.generate_id(name, run["sent_at"]),
            name=name,
            published=run["sent_at"],
            description=description,
            report_types=["threat-report"],
            labels=[LABEL, DARK_WEB] if dark else [LABEL],
            created_by_ref=AUTHOR.id,
            object_refs=[obs.id, *[r.id for r in posts]],  # its posts, each kept once (#174)
            object_marking_refs=AMBER,
            external_references=[{"source_name": "LeakRadar", "external_id": str(run["id"])}],
            x_opencti_content=content,
            allow_custom=True,
        ),
    ]


FULL_TEXT = 20000  # characters of a dark web post kept in its own Report (#174)


def _when(post: dict) -> datetime:
    """When the post was published, else when LeakRadar saw it, else now."""
    for key in ("published_at", "ingested_at"):
        try:
            return datetime.fromisoformat(str(post[key]).replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            continue
    return datetime.now(UTC)


def post_report(post: dict, entity_ids: list[str], reveal: str = "") -> stix2.Report:
    """One dark web post as its own Report (#174). The id comes from LeakRadar's post id only,
    so the same post saved again (another word, day, alert or click) updates this Report and
    adds the new entity, never a duplicate. The text is the whole post as found (#203)."""
    pid = str(post["id"])
    title = " ".join(str(post.get("title") or "untitled post").split())
    fields = [f"**title:** {md_safe(title)}"]
    fields += [f"**{DARK_WEB_NAMES[f]}:** {_shown('dark_web', f, post[f])}"
              for f in ("author", "source_name", "published_at", "target", "source_ref")
              if post.get(f) not in (None, "")]  # fmt: skip
    pdf = {"title": title}
    pdf |= {DARK_WEB_NAMES[f]: _plain("dark_web", f, post[f])
            for f in ("author", "source_name", "published_at", "target", "source_ref")
            if post.get(f) not in (None, "")}  # fmt: skip
    # the post itself in a plain-text block: nothing in it renders (images, links, HTML)
    found = str(post.get("content") or "")[:FULL_TEXT]
    text = found.replace("`" * 3, "` ` `")
    name = str(post.get("source_name") or "dark web")[:100]
    forum = {"source_name": name, "external_id": pid}
    if post.get("source_ref"):
        forum["url"] = bare_url(post["source_ref"])
    refs = [forum]
    if reveal:
        refs.append({"source_name": "HEX703 full post (admins)",
                     "url": f"{reveal}?id={urllib.parse.quote(pid, safe='')}"})  # fmt: skip
    return stix2.Report(
        id=pycti.Report.generate_id(f"leakradar dark web post {pid}", "2000-01-01T00:00:00Z"),
        name=f"Dark web: {redact(title)[:200]}",  # names reach alerts and logs: masked
        # OpenCTI also merges Reports with the same name and published time (#201): the post id sets
        # the milliseconds. shortcut: 1 in 1000 such pairs still merge; use more digits if seen
        published=_when(post) + timedelta(milliseconds=zlib.crc32(pid.encode()) % 1000),
        description="  \n".join(fields) + "\n\n" + "`" * 3 + "text\n" + text + "\n" + "`" * 3,
        report_types=["threat-report"],
        labels=[LABEL, DARK_WEB],
        created_by_ref=AUTHOR.id,
        object_refs=entity_ids,
        object_marking_refs=AMBER,
        external_references=refs,
        x_opencti_content=f"<p>{_html_fields(pdf)}</p><p>{_html(found)}</p>",
        allow_custom=True,
    )


def logins_report(target: str, group: str, leaks: list[dict]) -> list:
    """Leaked logins for a domain group or one e-mail (#178) as [accounts..., observable, Report].
    Each unlocked account is an Email-Addr or User-Account (OpenCTI keeps one per value, so a
    second save adds nothing new); a locked one is a line with its masked name only. An
    unlocked login's password is in its line of the Report (D13, #203), never on the account. The
    Report's id comes from the target and group, so saving again updates it."""
    obs = observable(target)
    accounts, rows, pdf = {}, [], []
    for leak in leaks:
        user = str(leak.get("username") or "").strip() if leak.get("unlocked") else ""
        if user:
            if "@" in user:
                account = stix2.EmailAddress(value=user.lower(), object_marking_refs=AMBER)
            else:
                account = stix2.UserAccount(user_id=user, account_login=user,
                                            object_marking_refs=AMBER)  # fmt: skip
            accounts[account.id] = account
        name = " ".join((user or str(leak.get("username_masked") or "?")).split())
        site = bare_url(leak["url"]) if leak.get("url") else "?"
        password = plain = "not unlocked"
        if leak.get("unlocked"):
            found = str(leak["password"]) if leak.get("password") else ""
            password = md_exact(found) if found else "none given"
            plain = "".join(_exact(found)) if found else "none given"
        added = " ".join(str(leak.get("added_at") or "?").split())
        strength = leak.get("password_strength") or 0
        rows.append(
            f"- **{md_safe(name)}** at {md_safe(site)}, added {md_safe(added)}, "
            f"password: {password} (strength {strength})"
        )
        pdf.append(
            f"<li><strong>{_html(name)}</strong> at {_html(site)}, added {_html(added)}, "
            f"password: {_html(plain)} (strength {_html(strength)})</li>"
        )
    label = f"{target} ({group})" if group else target
    name = f"LeakRadar leaked logins: {label}"
    description = "\n".join([f"{len(leaks)} leaked logins for {md_safe(label)}, "
                              f"{len(accounts)} unlocked:", "",
                              *rows])  # fmt: skip
    content = (f"<p>{len(leaks)} leaked logins for {_html(label)}, {len(accounts)} unlocked:</p>"
               f"<ul>{''.join(pdf)}</ul>")  # fmt: skip
    report = stix2.Report(
        id=pycti.Report.generate_id(
            f"leakradar leaked logins {target} {group}", "2000-01-01T00:00:00Z"
        ),
        name=name,
        published=datetime.now(UTC),
        description=description,
        report_types=["threat-report"],
        labels=[LABEL, "leaked-login"],
        created_by_ref=AUTHOR.id,
        object_refs=[obs.id, *accounts],
        object_marking_refs=AMBER,
        x_opencti_content=content,
        allow_custom=True,
    )
    return [*accounts.values(), obs, report]


def bundle(objects: list) -> str:
    return stix2.Bundle(objects=[AUTHOR, *objects], allow_custom=True).serialize()
