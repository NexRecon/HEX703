"""An NVD record -> the STIX Vulnerability OpenCTI already has for that CVE, with NVD's details.

Same id (pycti generate_id on the CVE name), author and fields as the official CVE connector,
so the import fills in the KEV entry instead of adding an object: description, CVSS v3.x
(NVD's own "Primary" score first) and v2, CWE, and the advisory links as external references.
"""

import pycti
import stix2

AUTHOR = stix2.Identity(
    id=pycti.Identity.generate_id("NIST NVD", "organization"),
    name="NIST NVD",
    identity_class="organization",
)

# OpenCTI field <- NVD cvssData key
CVSS3 = {
    "x_opencti_cvss_vector_string": "vectorString",
    "x_opencti_cvss_base_score": "baseScore",
    "x_opencti_cvss_base_severity": "baseSeverity",
    "x_opencti_cvss_attack_vector": "attackVector",
    "x_opencti_cvss_attack_complexity": "attackComplexity",
    "x_opencti_cvss_privileges_required": "privilegesRequired",
    "x_opencti_cvss_user_interaction": "userInteraction",
    "x_opencti_cvss_scope": "scope",
    "x_opencti_cvss_confidentiality_impact": "confidentialityImpact",
    "x_opencti_cvss_integrity_impact": "integrityImpact",
    "x_opencti_cvss_availability_impact": "availabilityImpact",
}
CVSS2 = {  # old CVEs on the KEV list often have only a v2 score
    "x_opencti_cvss_v2_base_score": "baseScore",
    "x_opencti_cvss_v2_access_vector": "accessVector",
    "x_opencti_cvss_v2_access_complexity": "accessComplexity",
    "x_opencti_cvss_v2_authentication": "authentication",
    "x_opencti_cvss_v2_confidentiality_impact": "confidentialityImpact",
    "x_opencti_cvss_v2_integrity_impact": "integrityImpact",
    "x_opencti_cvss_v2_availability_impact": "availabilityImpact",
}


def _primary(entries: list) -> dict:
    """NVD's own score ("Primary") before a vendor's ("Secondary")."""
    return next((e for e in entries if e.get("type") == "Primary"), entries[0])["cvssData"]


def _time(nvd: str) -> str:
    return nvd if nvd.endswith("Z") else nvd + "Z"  # NVD times are UTC without a zone


def vulnerability(cve: dict) -> stix2.Vulnerability:
    name = cve["id"]
    metrics = cve.get("metrics") or {}
    props = {}
    if v3 := metrics.get("cvssMetricV31") or metrics.get("cvssMetricV30"):
        data = _primary(v3)
        props |= {k: data[n] for k, n in CVSS3.items() if n in data}
    if v2 := metrics.get("cvssMetricV2"):
        data = _primary(v2)
        props |= {k: data[n] for k, n in CVSS2.items() if n in data}
    cwes = {
        d["value"]
        for w in cve.get("weaknesses") or []
        for d in w.get("description") or []
        if d.get("value", "").startswith("CWE-")
    }
    if cwes:
        props["x_opencti_cwe"] = sorted(cwes)
    refs = {f"https://nvd.nist.gov/vuln/detail/{name}": "NIST NVD"}
    for r in cve.get("references") or []:
        refs.setdefault(r["url"], r.get("source") or "NVD reference")
    description = next(
        (d["value"] for d in cve.get("descriptions") or [] if d.get("lang") == "en"), None
    )
    return stix2.Vulnerability(
        id=pycti.Vulnerability.generate_id(name),
        name=name,
        created=_time(cve["published"]),
        modified=_time(cve["lastModified"]),
        description=description,
        created_by_ref=AUTHOR.id,
        external_references=[{"source_name": s, "url": u} for u, s in refs.items()],
        allow_custom=True,
        **props,
    )


def bundle(vulnerabilities: list) -> str:
    return stix2.Bundle(objects=[AUTHOR, *vulnerabilities], allow_custom=True).serialize()
