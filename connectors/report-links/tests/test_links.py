import pycti

from connector_report_links import links
from hex_common.countries import Country

SYRIA = Country("location--00000000-0000-4000-8000-000000000002", ("Syria",))


def test_cves_indicators_and_countries_become_report_links():
    text = "Actor exploits CVE-2026-41940 against targets in Syria from evil[.]example"
    new, ids = links.objects(text, [SYRIA])
    assert sorted(o.type for o in new) == ["domain-name", "identity", "vulnerability"]
    vuln = next(o for o in new if o.type == "vulnerability")
    domain = next(o for o in new if o.type == "domain-name")
    assert vuln.id == pycti.Vulnerability.generate_id("CVE-2026-41940")
    assert ids == [vuln.id, domain.id, SYRIA.id]  # the author is imported, not linked


def test_created_objects_carry_the_author_and_a_confidence_below_official_data():
    new, _ = links.objects("CVE-2026-41940 and evil[.]example", [])
    vuln = next(o for o in new if o.type == "vulnerability")
    assert vuln.created_by_ref == links.AUTHOR.id and vuln.confidence == links.CONFIDENCE < 100
    domain = next(o for o in new if o.type == "domain-name")
    assert domain.x_opencti_created_by_ref == links.AUTHOR.id


def test_same_observable_twice_is_one_link_and_nothing_found_is_empty():
    new, ids = links.objects("evil[.]example and evil[.]example", [])
    assert len(ids) == 1
    assert links.objects("a vendor blog about hiring", [SYRIA]) == ([], [])


def test_bundle_serializes_with_observables_and_their_author():
    import json

    new, _ = links.objects("Indicators of compromise: evil[.]example, md5 " + "ab" * 16, [])
    types = sorted(o["type"] for o in json.loads(links.bundle(new))["objects"])
    assert types == ["domain-name", "file", "identity"]
