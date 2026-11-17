"""Indicators in report text, only where the author marked them as indicators.

Network indicators are taken only when defanged (`hxxp://`, `evil[.]com`, `1.2.3[.]4`):
authors defang on purpose to mark an indicator, so ordinary links and names in the prose are
left alone. File hashes (MD5, SHA-1, SHA-256) are taken only when the text talks about
indicators or hashes at all (an IOC section, "SHA256", "hash"): a run of hex digits alone is
often a git commit or a serial number. Linear in the text length: the text is split into
tokens first, so a long unbroken run (e.g. an inline image) cannot make a pattern backtrack.
"""

import ipaddress
import re
from dataclasses import dataclass, field

HASHES = {32: "MD5", 40: "SHA-1", 64: "SHA-256"}
_HASH = re.compile(r"[0-9a-f]+")  # applied to whole tokens, length checked after
_IOC_WORDS = re.compile(
    r"\b(?:indicators? of compromise|iocs?|md5|sha-?1|sha-?256|hash(?:es)?)\b", re.I
)
_SPLIT = re.compile(r"[\s<>\"'`|,;]+")
_MARK = re.compile(r"\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)|hxxps?|\[:\]|\[://\]", re.I)
_REFANG = [
    (re.compile(r"hxxp", re.I), "http"),
    (re.compile(r"\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)", re.I), "."),
    (re.compile(r"\[://\]"), "://"),
    (re.compile(r"\[:\]"), ":"),
]
_DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
# Defanged file names look like domains; these "TLDs" are file types in a report.
FILE_TYPES = {"exe", "dll", "bin", "bat", "cmd", "ps1", "vbs", "js", "jar", "hta", "lnk", "msi",
              "scr", "sys", "doc", "docx", "docm", "xls", "xlsx", "xlsm", "pdf", "rtf", "zip",
              "rar", "7z", "iso", "img", "sh", "py", "elf", "apk", "dmg"}  # fmt: skip


@dataclass
class Found:
    hashes: dict[str, list[str]] = field(default_factory=dict)  # MD5/SHA-1/SHA-256 -> values
    ipv4: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)


def refang(token: str) -> str:
    for pattern, plain in _REFANG:
        token = pattern.sub(plain, token)
    token = token.lstrip("([{")
    # Trailing prose punctuation and closing brackets, but a ")" only when it closes nothing
    # inside (keeps .../A_(b)). Counted once and cut once: linear however long the tail.
    opens, closes, end = token.count("("), token.count(")"), len(token)
    while end:
        c = token[end - 1]
        if c == ")" and opens < closes:
            closes -= 1
        elif c not in ".:!?]}":
            break
        end -= 1
    return token[:end]


def _host(value: str) -> str | None:
    """A public IPv4 (port dropped) or a domain that is not a file name, else None."""
    host = value.split("/", 1)[0].lower()
    if re.fullmatch(r"[^:]+:\d{1,5}", host):  # drop a port, for an IP or a domain
        host = host.rsplit(":", 1)[0]
    try:
        ip = ipaddress.IPv4Address(host)
    except ValueError:
        if _DOMAIN.match(host) and host.rsplit(".", 1)[1] not in FILE_TYPES:
            return host
        return None
    return str(ip) if ip.is_global else None  # a defanged private address is an example


def indicators(text: str) -> Found:
    found = Found()
    tokens = [t for t in _SPLIT.split(text) if t]
    if _IOC_WORDS.search(text):
        parts = (p for t in tokens for p in re.split(r"[:=]", t))  # SHA256:<hash>, md5=<hash>
        for t in dict.fromkeys(p.strip(".()[]").lower() for p in parts):
            if len(t) in HASHES and _HASH.fullmatch(t) and re.search("[a-f]", t):
                found.hashes.setdefault(HASHES[len(t)], []).append(t)
    for token in dict.fromkeys(t for t in tokens if _MARK.search(t)):
        value = refang(token)
        if re.match(r"^https?://[^/\s]+\.[^/\s]+", value, re.I):
            if _host(value.split("://", 1)[1]):
                found.urls.append(value)
        elif host := _host(value):
            if "/" in value:  # defanged host with a path but no scheme
                found.urls.append("http://" + value)
            elif re.fullmatch(r"[\d.]+", host):
                found.ipv4.append(host)
            else:
                found.domains.append(host)
    found.urls, found.ipv4, found.domains = (
        list(dict.fromkeys(x)) for x in (found.urls, found.ipv4, found.domains)
    )
    return found
