"""CISA's own KEV fields as a Note on each KEV CVE (#75): required action, due date, ransomware.

The official kev connector maps only CISA's shortDescription; requiredAction, dueDate and
knownRansomwareCampaignUse are dropped, so a CVE page cannot show what CISA asks defenders to
do. Each pass reads CISA's catalog (the file the kev connector reads too) and adds one Note,
authored by CISA, to every KEV CVE in OpenCTI that has none yet.
"""

import logging

import pycti
import requests
import stix2

FEED = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
ABSTRACT = "CISA KEV: required action"
NEEDED = ("cveID", "requiredAction", "dueDate", "knownRansomwareCampaignUse", "dateAdded")
log = logging.getLogger(__name__)
# the same author the official kev connector gives its CVEs
AUTHOR = stix2.Identity(
    id=pycti.Identity.generate_id(
        "Cybersecurity and Infrastructure Security Agency", "organization"
    ),
    name="Cybersecurity and Infrastructure Security Agency",
    identity_class="organization",
)

_KEV_CVES = """query KevCves($filters: FilterGroup, $after: ID) {
  vulnerabilities(first: 500, after: $after, filters: $filters) {
    edges { node { name } }
    pageInfo { endCursor hasNextPage }
  }
}"""
_KEV_FILTERS = {"mode": "and", "filterGroups": [],
                "filters": [{"key": ["x_opencti_cisa_kev"], "values": ["true"]}]}  # fmt: skip

_NOTED = """query KevNotes($filters: FilterGroup, $after: ID) {
  notes(first: 500, after: $after, filters: $filters) {
    edges { node { createdBy { standard_id } objects(first: 5, types: ["Vulnerability"]) {
      edges { node { ... on Vulnerability { name } } } } } }
    pageInfo { endCursor hasNextPage }
  }
}"""
_NOTED_FILTERS = {"mode": "and", "filterGroups": [],
                  "filters": [{"key": ["attribute_abstract"], "values": [ABSTRACT]}]}  # fmt: skip


def _pages(client, query: str, filters: dict, key: str):
    after = None
    while True:
        page = client.query(query, {"filters": filters, "after": after})["data"][key]
        yield from (e["node"] for e in page["edges"])
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def catalog(session=requests) -> list[dict]:
    r = session.get(FEED, timeout=60)
    r.raise_for_status()
    return r.json()["vulnerabilities"]


def to_note(client, entries: list[dict]) -> list[dict]:
    """Catalog entries for CVEs that are in OpenCTI and have no KEV note yet.

    shortcut: a CVE that has its note is not looked at again, so when CISA rewords an entry
    the note keeps the old text; compare contents and update if that starts to matter."""
    in_opencti = {n["name"] for n in _pages(client, _KEV_CVES, _KEV_FILTERS, "vulnerabilities")}
    noted = {
        o["node"]["name"]
        for n in _pages(client, _NOTED, _NOTED_FILTERS, "notes")
        if (n.get("createdBy") or {}).get("standard_id") == AUTHOR.id  # someone's look-alike: no
        for o in n["objects"]["edges"]
        if o["node"]
    }
    todo = in_opencti - noted
    complete = [e for e in entries if all(e.get(k) for k in NEEDED)]
    if len(complete) < len(entries):  # one odd entry must not stop every other note
        log.warning("CISA catalog: %d entries without %s skipped",
                    len(entries) - len(complete), "/".join(NEEDED))  # fmt: skip
    return [e for e in complete if e["cveID"] in todo]


def note(entry: dict) -> stix2.Note:
    content = "\n\n".join([
        f"**{entry['cveID']}**",  # in the text, so twin entries (same wording) get two notes
        f"**Required action:** {entry['requiredAction']}",
        f"**Due date:** {entry['dueDate']}",
        f"**Known ransomware campaign use:** {entry['knownRansomwareCampaignUse']}",
        f"**Added to KEV:** {entry['dateAdded']}",
        *([f"**CISA notes:** {entry['notes']}"] if entry.get("notes") else []),
    ])  # fmt: skip
    created = f"{entry['dateAdded']}T00:00:00Z"
    return stix2.Note(
        id=pycti.Note.generate_id(created, content),
        created=created,
        abstract=ABSTRACT,
        content=content,
        created_by_ref=AUTHOR.id,
        object_refs=[pycti.Vulnerability.generate_id(entry["cveID"])],
        external_references=[{"source_name": "CISA KEV", "url": FEED}],
    )


def bundle(notes: list) -> str:
    return stix2.Bundle(objects=[AUTHOR, *notes], allow_custom=True).serialize()
