"""Secrets out of free text before it is stored (#139): dark web posts quote stolen credentials.

Removed: private key blocks (PEM, PGP), url:user:password lines, user:password@ in URLs, password/token/
key assignments ("password is ..." too), Authorization/Bearer values, e-mail:password pairs and long token-like strings
(keys, hashes, cookies).
E-mail addresses keep their first letter and domain, as LeakRadar masks usernames.

shortcut: a bare user:password pair with no e-mail, URL or keyword around it is not caught;
extend the rules if real posts show them.
"""

import re

_HOST = r"[\w-]+(?:\.[\w-]+)*\.[A-Za-z][\w-]+"  # ends in a name, so 1.2 is not a host
_VALUE = r"(?:\"[^\"]*\"|'[^']*'|\S+)"  # a quoted value counts as one
_LIKE_PASSWORD = r"(?=\S*[\d!#$%^&*])\S+"  # has a digit or a symbol: not a plain word

_RULES = [
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY[A-Z ]*-----.*?(?:-----END [A-Z ]*-----|$)", re.S
        ),
        "[private key]",
    ),  # fmt: skip
    # host/path:user:password (stealer log lines), with or without a scheme
    (re.compile(rf"((?:\w+://)?{_HOST}(?::\d+)?(?:/[^\s:]*)?):[^\s:]+:\S+"), r"\1 [redacted]"),
    (re.compile(r"(\w+://)[^/\s@]+@"), r"\1"),  # user:password@ after a scheme
    (re.compile(rf"(?<![\w/:])[^\s/@:]+:[^\s/@]+@(?={_HOST})"), ""),  # and without one
    (
        re.compile(
            r"(?i)\b(pass(?:word|wd|code)?s?|pwd|pin|secret|token|api[ _-]?key|cookie"
            rf"|session[ _-]?(?:id|token))\s*(?:[:=]|\bis\b)\s*{_VALUE}"
        ),
        r"\1: [redacted]",
    ),  # fmt: skip
    (re.compile(rf"(?i)\b(authorization:\s*\w+|bearer)\s+{_VALUE}"), r"\1 [redacted]"),
    # e-mail then password: always after : or |, after , ; or a space when it looks like one
    (
        re.compile(
            rf"([\w.+-]+@{_HOST})(?:\s*[:|]\s*\S+|\s*[,;]?\s+{_LIKE_PASSWORD}"
            rf"|,{_LIKE_PASSWORD})"
        ),
        r"\1 [redacted]",
    ),  # fmt: skip
    (re.compile(r"[A-Za-z0-9_+=]{32,}"), "[redacted]"),  # keys, hashes; not hyphenated slugs
    (re.compile(rf"([\w+-])[\w.+-]*@({_HOST})"), r"\1***@\2"),
]


def redact(text: str) -> str:
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    return text


def snippet(text: str, limit: int) -> str:
    """One line, redacted, then cut: redacting first so a cut never splits a secret in two."""
    text = redact(" ".join(str(text).split()))
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
