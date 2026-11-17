"""Which watchlist terms (hex_common.watchlist) a message names.

Case-insensitive and whole-word, so "acme" does not match "acmesoft". A domain also matches
its subdomains (mail.example.com) but not a longer domain (example.com.evil.net).
"""

import re
from functools import cache

from hex_common.watchlist import Term


@cache
def _pattern(kind: str, value: str) -> re.Pattern:
    v = re.escape(value.strip().lower().lstrip("*.") if kind == "domain" else value.strip())
    end = r"(?![\w-]|\.[\w-])"  # no more name after it, a closing full stop is fine
    if kind == "domain":
        return re.compile(r"(?<![\w.-])(?:[\w-]+\.)*" + v + end, re.IGNORECASE)
    if kind == "email":
        return re.compile(r"(?<![\w.+-])" + v + end, re.IGNORECASE)
    return re.compile(r"(?<!\w)" + v + r"(?!\w)", re.IGNORECASE)


def hits(text: str, terms) -> list[Term]:
    return [t for t in terms if t.value.strip() and _pattern(t.kind, t.value).search(text)]
