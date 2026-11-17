"""Finding terms, countries and CVE ids in free text (Telegram messages, report text).

Shared by connectors/telegram and connectors/report-links (#94).

Every term matches as whole words, case-insensitive, so "acme" does not match "acmesoft";
spaces inside a term match any run of whitespace. A domain also matches its subdomains
(mail.example.com) but not a longer domain (example.com.evil.net).

Text and terms are normalized first: Arabic diacritics, tatweel and zero-width characters
are dropped (they hide words from an exact match), and Arabic letters with common variant
spellings are folded (hamza forms of alef, alef maqsura, taa marbuta, Persian kaf and ya);
Arabic-Indic and Persian digits become 0-9.

An Arabic term also matches with the particles Arabic writes joined to a word: and (wa, fa),
in / like / for (bi, ka, li), the article (al, li + al = lil), and common endings (pronouns,
dual, plural). A term ending in alef, like a country, also matches its adjective forms:
Syria matches "and Syria", "in Syria", "the Syrian", "Syrians".
"""

import re
from functools import cache

from hex_common.watchlist import Term

# Arabic letters by name: code stays ASCII (CI allows Arabic script only in locales/).
ALEF, BA, TA, HA, WAW, YA = "\u0627", "\u0628", "\u062a", "\u0647", "\u0648", "\u064a"
FA, KAF, LAM, MIM, NUN = "\u0641", "\u0643", "\u0644", "\u0645", "\u0646"
AL = ALEF + LAM  # the article

_DROP = re.compile("[\u064b-\u065f\u0670\u0640\u200b-\u200f\u2060\ufeff]")  # marks, tatweel
_FOLD = str.maketrans(  # hamza alefs, alef wasla, alef maqsura, taa marbuta, Persian kaf, ya
    "\u0623\u0625\u0622\u0671\u0649\u0629\u06a9\u06cc", ALEF * 4 + YA + HA + KAF + YA
) | str.maketrans(  # Arabic-Indic and Persian digits -> 0-9 (CVE ids, numbers in terms)
    "".join(chr(c) for c in [*range(0x660, 0x66A), *range(0x6F0, 0x6FA)]), "0123456789" * 2
)
_ARABIC = re.compile("[\u0621-\u064a]")

# Joined in front: and (wa, fa), then in / like / for (bi, ka, li), then the article;
# li + al is written lil.
_PREFIX = f"(?:[{WAW}{FA}]?(?:[{BA}{KAF}]?{AL}|{LAM}{LAM}|[{BA}{KAF}{LAM}])?)"
_PREFIX_ARTICLE = f"(?:[{WAW}{FA}]?(?:[{BA}{KAF}]?{AL}|{LAM}{LAM}))"  # term has the article
# Joined at the end: his, her, their (2, f), your (m, f), my, our; dual and plurals.
_ENDINGS = "(?:" + "|".join(
    [HA, HA + ALEF, HA + MIM, HA + MIM + ALEF, HA + NUN, KAF, KAF + MIM, KAF + NUN, YA,
     NUN + ALEF, ALEF + NUN, YA + NUN, WAW + NUN, ALEF + TA]
) + ")?"  # fmt: skip
# After a term minus its final alef (Syri-a): -a, -an (taa marbuta folded to ha), plurals.
_ADJECTIVE = "(?:" + "|".join([ALEF, HA, YA + NUN, WAW + NUN, ALEF + TA]) + ")?"


def normalize(text: str) -> str:
    return _DROP.sub("", text).translate(_FOLD)


def _words(value: str) -> str:
    return re.escape(value).replace(r"\ ", r"\s+")


def _arabic(value: str) -> str:
    prefix = _PREFIX
    if value.startswith(AL) and len(value) > 4:
        prefix, value = _PREFIX_ARTICLE, value[2:]
    if value.endswith(ALEF) and len(value) >= 4:
        return prefix + _words(value[:-1]) + _ADJECTIVE
    return prefix + _words(value) + _ENDINGS


@cache
def _pattern(kind: str, value: str) -> re.Pattern:
    value = normalize(" ".join(value.split()))
    end = r"(?![\w-]|\.[\w-])"  # no more name after it, a closing full stop is fine
    if kind == "domain":
        v = re.escape(value.lower().lstrip("*."))
        return re.compile(r"(?<![\w.-])(?:[\w-]+\.)*" + v + end, re.IGNORECASE)
    if kind == "email":
        return re.compile(r"(?<![\w.+-])" + re.escape(value) + end, re.IGNORECASE)
    body = _arabic(value) if _ARABIC.search(value) else _words(value)
    return re.compile(r"(?<!\w)" + body + r"(?!\w)", re.IGNORECASE)


def found(normalized: str, kind: str, value: str) -> bool:
    """Whether `value` (a term of `kind`) occurs in text already passed through normalize()."""
    return bool(value.strip()) and _pattern(kind, value).search(normalized) is not None


def hits(text: str, terms) -> list[Term]:
    text = normalize(text)
    return [t for t in terms if found(text, t.kind, t.value)]


_CVE = re.compile(r"(?<![\w-])CVE-([0-9]{4})-([0-9]{4,7})(?!\w)", re.IGNORECASE)


def cve_ids(text: str) -> list[str]:
    """CVE ids the text names, upper-case, each once, in order; hidden characters and
    Arabic-Indic digits do not hide one."""
    return list(dict.fromkeys(f"CVE-{y}-{n}" for y, n in _CVE.findall(normalize(text))))
