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


def objects(text: str, known_countries) -> tuple[list, list[str]]:
    """-> (objects to import, ids to add to the report)."""
    new = [
        stix2.Vulnerability(id=pycti.Vulnerability.generate_id(n), name=n) for n in cve_ids(text)
    ]
    found = extract.indicators(text)
    for kind, values in found.hashes.items():
        new += [stix2.File(hashes={kind: v}) for v in values]
    new += [stix2.IPv4Address(value=v) for v in found.ipv4]
    new += [stix2.DomainName(value=v) for v in found.domains]
    new += [stix2.URL(value=v) for v in found.urls]
    ids = [o.id for o in new] + countries.mentioned(text, known_countries)
    return new, list(dict.fromkeys(ids))
