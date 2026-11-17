"""Indicators in report text, only where the author marked them as indicators.

File hashes (MD5, SHA-1, SHA-256) are unambiguous and always taken. Network indicators are
taken only when defanged (`hxxp://`, `evil[.]com`, `1.2.3[.]4`): authors defang on purpose to
mark an indicator, so ordinary links and vendor names in the prose are left alone.
"""

import ipaddress
import re
from dataclasses import dataclass, field

_HEX = "0-9a-fA-F"
HASHES = {"MD5": 32, "SHA-1": 40, "SHA-256": 64}
_HASH = {k: re.compile(rf"(?<![{_HEX}])[{_HEX}]{{{n}}}(?![{_HEX}])") for k, n in HASHES.items()}

_MARK = r"(?:\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)|hxxps?|\[:\]|\[://\])"
_DEFANGED = re.compile(rf"[^\s<>\"'`]*{_MARK}[^\s<>\"'`]*", re.IGNORECASE)
_REFANG = [
    (re.compile(r"hxxp", re.I), "http"),
    (re.compile(r"\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)", re.I), "."),
    (re.compile(r"\[://\]"), "://"),
    (re.compile(r"\[:\]"), ":"),
]
_DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")


@dataclass
class Found:
    hashes: dict[str, list[str]] = field(default_factory=dict)  # MD5/SHA-1/SHA-256 -> values
    ipv4: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)


def refang(token: str) -> str:
    for pattern, plain in _REFANG:
        token = pattern.sub(plain, token)
    return token.strip(".,;:!?)]}(['\"")


def indicators(text: str) -> Found:
    found = Found()
    for kind, pattern in _HASH.items():
        if values := list(dict.fromkeys(v.lower() for v in pattern.findall(text))):
            found.hashes[kind] = values
    for token in dict.fromkeys(_DEFANGED.findall(text)):
        value = refang(token)
        if re.match(r"^https?://\S+\.\S+", value, re.I):
            found.urls.append(value)
            continue
        try:
            ip = ipaddress.IPv4Address(value)
        except ValueError:
            if _DOMAIN.match(value.lower()):
                found.domains.append(value.lower())
        else:
            if ip.is_global:  # a defanged private or reserved address is an example, not an IOC
                found.ipv4.append(str(ip))
    found.urls, found.ipv4, found.domains = (
        list(dict.fromkeys(x)) for x in (found.urls, found.ipv4, found.domains)
    )
    return found
