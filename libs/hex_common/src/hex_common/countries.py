"""Countries a message names, from each OpenCTI Country's name and aliases (#88).

Matched like an Arabic-aware watchlist keyword (textmatch.py). Latin aliases of 3 characters or
fewer are skipped: they are ISO codes (SY, SYR), and as words they match ordinary text ("us").
OpenCTI's names are official ("Syrian Arab Republic"), so analysts add the names people
write as aliases of the countries that matter (Syria, and the Arabic name).
"""

from dataclasses import dataclass

from hex_common import textmatch as match

_QUERY = """query TelegramCountries($after: ID) {
  countries(first: 500, after: $after) {
    edges { node { standard_id name x_opencti_aliases } }
    pageInfo { endCursor hasNextPage }
  }
}"""


def _iso(name: str) -> bool:
    """An ISO code (SY, SYR): short Latin letters. Short Arabic names (Egypt, Qatar) stay."""
    name = name.strip()
    return len(name) <= 3 and name.isascii()


@dataclass(frozen=True)
class Country:
    id: str  # standard_id
    names: tuple[str, ...]


def read(client) -> list[Country]:
    """All countries. `client` is a pycti OpenCTIApiClient (anything with .query)."""
    found, after = [], None
    while True:
        page = client.query(_QUERY, {"after": after})["data"]["countries"]
        for e in page["edges"]:
            n = e["node"]
            names = [n["name"], *(n.get("x_opencti_aliases") or [])]
            found.append(Country(n["standard_id"], tuple(x for x in names if not _iso(x))))
        if not page["pageInfo"]["hasNextPage"]:
            return found
        after = page["pageInfo"]["endCursor"]


def mentioned(text: str, countries) -> list[str]:
    """standard_ids of the countries the text names."""
    text = match.normalize(text)
    return [c.id for c in countries if any(match.found(text, "keyword", n) for n in c.names)]
