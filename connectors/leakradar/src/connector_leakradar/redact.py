"""Secrets masked in free text: Report names (alerts and logs show them), Search previews (#139).

Removed: private key blocks (PEM, PGP), url:user:password lines, user:password@ in URLs,
password/token/key assignments ("password is ...", "password - ...", Arabic password words
too, #142; the value up to 4 words when unquoted), login/user name followed by / and a
password, Authorization/Bearer values,
e-mail:password pairs and long token-like strings (keys, hashes, cookies).
E-mail addresses keep their first letter and domain, as LeakRadar masks usernames.

shortcut: a JSON-quoted key ("password": "x"), a bare user:password pair, or an e-mail followed by a
plain-word password, with no
keyword around it is not caught (it reads like ordinary text); extend the rules if real posts
show them.
"""

import re

_HOST = r"[\w-]+(?:\.[\w-]+)*\.[A-Za-z][\w-]+"  # ends in a name, so 1.2 is not a host
_VALUE = r"(?:\"[^\"]*\"|'[^']*'|\S+)"  # a quoted value counts as one
# after a password word: quoted, or up to 4 words, stopping at , ; | or an Arabic comma
_SECRET = r"(?:\"[^\"]*\"|'[^']*'|[^\s,;|\u060c]+(?:[ \t]+[^\s,;|\u060c]+){0,3})"
# Arabic words for password, by code point (code stays ASCII): kalimat al-murur / al-sirr
# (taa marbuta or ha), al-raqm al-sirri, basward
_AR_PASSWORD = ("\u0643\u0644\u0645[\u0629\u0647] (?:\u0627\u0644)?"
                "(?:\u0645\u0631\u0648\u0631|\u0633\u0631)"
                "|(?:\u0627\u0644)?\u0631\u0642\u0645 (?:\u0627\u0644)?\u0633\u0631\u064a"
                "|(?:\u0627\u0644)?\u0628\u0627\u0633\u0648\u0631\u062f")  # fmt: skip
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
            rf"|session[ _-]?(?:id|token)|{_AR_PASSWORD})\s*(?:[:=\-/\uff1a]|\bis\b)\s*{_SECRET}"
        ),
        r"\1: [redacted]",
    ),  # fmt: skip
    (re.compile(rf"(?i)\b(authorization:\s*\w+|bearer)\s+{_VALUE}"), r"\1 [redacted]"),
    # login admin / password, user: admin | password
    (
        re.compile(r"(?i)\b(login|user(?:name)?)\s*[:=]?\s*([^\s/|:]+)\s*[/|]\s*\S+"),
        r"\1 \2 [redacted]",
    ),  # fmt: skip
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
