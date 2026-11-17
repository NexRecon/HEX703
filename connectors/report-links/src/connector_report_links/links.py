"""What one report's text names, as STIX objects to import and the ids to link to the report.

CVEs and countries come from the shared matching (hex_common.textmatch, hex_common.countries);
hashes and defanged network indicators from extract.py. Ids are deterministic, so a CVE or an
observable that already exists is linked, not duplicated. A mention is not a claim: only
containment in the report is added, no relationship.
"""

import pycti
import stix2

from connector_report_links import extract
from hex_common import countries
from hex_common.textmatch import cve_ids

AUTHOR = stix2.Identity(
    id=pycti.Identity.generate_id("HEX703 report links", "system"),
    name="HEX703 report links",
    identity_class="system",
)
# Objects it creates carry 75: below official data (100), so linking a CVE that exists never
# overwrites its fields. Adding to the report itself still needs the user's 100.
CONFIDENCE = 75


def objects(text: str, known_countries) -> tuple[list, list[str]]:
    """-> (objects to import, ids to add to the report)."""
    meta = {"created_by_ref": AUTHOR.id, "confidence": CONFIDENCE}
    new = [
        stix2.Vulnerability(id=pycti.Vulnerability.generate_id(n), name=n, **meta)
        for n in cve_ids(text)
    ]
    found = extract.indicators(text)
    obs = {"allow_custom": True, "x_opencti_created_by_ref": AUTHOR.id}
    for kind, values in found.hashes.items():
        new += [stix2.File(hashes={kind: v}, **obs) for v in values]
    new += [stix2.IPv4Address(value=v, **obs) for v in found.ipv4]
    new += [stix2.DomainName(value=v, **obs) for v in found.domains]
    new += [stix2.URL(value=v, **obs) for v in found.urls]
    ids = [o.id for o in new] + countries.mentioned(text, known_countries)
    return ([AUTHOR, *new] if new else []), list(dict.fromkeys(ids))


def bundle(new: list) -> str:
    """The objects as one STIX bundle (observables carry OpenCTI's author property)."""
    return stix2.Bundle(objects=new, allow_custom=True).serialize()
