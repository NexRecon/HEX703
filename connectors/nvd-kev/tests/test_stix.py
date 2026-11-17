import json

import pycti

from connector_nvd_kev import stix


def record(**over):
    cve = {
        "id": "CVE-2020-0001",
        "published": "2020-01-14T23:15:12.257",
        "lastModified": "2024-11-21T04:52:46.123",
        "descriptions": [{"lang": "es", "value": "otro"}, {"lang": "en", "value": "A flaw."}],
        "metrics": {
            "cvssMetricV31": [
                {"type": "Secondary", "cvssData": {"baseScore": 7.5, "baseSeverity": "HIGH"}},
                {"type": "Primary", "cvssData": {"baseScore": 9.8, "baseSeverity": "CRITICAL",
                 "attackVector": "NETWORK", "vectorString": "CVSS:3.1/AV:N"}},
            ],
            "cvssMetricV2": [{"type": "Primary", "cvssData": {"baseScore": 10.0, "accessVector": "NETWORK"}}],  # noqa: E501
        },
        "weaknesses": [
            {"description": [{"value": "CWE-77"}, {"value": "NVD-CWE-Other"}]},
            {"description": [{"value": "CWE-20"}, {"value": "CWE-77"}]},
        ],
        "references": [
            {"url": "https://vendor.example/advisory", "source": "psirt@vendor.example"},
            {"url": "https://vendor.example/advisory", "source": "duplicate"},
        ],
    }  # fmt: skip
    return cve | over


def test_same_id_as_the_kev_entry_and_nvd_details():
    v = stix.vulnerability(record())
    assert v.id == pycti.Vulnerability.generate_id("CVE-2020-0001")
    assert v.description == "A flaw."
    assert v.created_by_ref == stix.AUTHOR.id
    assert v.created.isoformat().startswith("2020-01-14T23:15:12")


def test_nvd_primary_score_before_vendor_score_and_v2_too():
    v = stix.vulnerability(record())
    assert v.x_opencti_cvss_base_score == 9.8
    assert v.x_opencti_cvss_base_severity == "CRITICAL"
    assert v.x_opencti_cvss_attack_vector == "NETWORK"
    assert v.x_opencti_cvss_v2_base_score == 10.0


def test_v30_used_when_no_v31_and_v2_only_cves_still_get_a_score():
    m = {"cvssMetricV30": [{"type": "Primary", "cvssData": {"baseScore": 8.8}}]}
    assert stix.vulnerability(record(metrics=m)).x_opencti_cvss_base_score == 8.8
    old = stix.vulnerability(record(metrics={"cvssMetricV2": [{"cvssData": {"baseScore": 9.3}}]}))
    assert old.x_opencti_cvss_v2_base_score == 9.3
    assert "x_opencti_cvss_base_score" not in old


def test_cwe_ids_once_and_advisory_links():
    v = stix.vulnerability(record())
    assert v.x_opencti_cwe == ["CWE-20", "CWE-77"]
    urls = [r.url for r in v.external_references]
    assert urls == [
        "https://nvd.nist.gov/vuln/detail/CVE-2020-0001",
        "https://vendor.example/advisory",
    ]


def test_record_without_metrics_maps_without_scores():
    v = stix.vulnerability(record(metrics={}, weaknesses=[], references=[]))
    assert "x_opencti_cvss_base_score" not in v and "x_opencti_cwe" not in v


def test_bundle_has_the_author_once():
    objects = json.loads(stix.bundle([stix.vulnerability(record())]))["objects"]
    assert [o["type"] for o in objects] == ["identity", "vulnerability"]
