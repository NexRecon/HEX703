import pycti

from connector_report_links import links
from hex_common.countries import Country

SYRIA = Country("location--00000000-0000-4000-8000-000000000002", ("Syria",))


def test_cves_indicators_and_countries_become_report_links():
    text = "Actor exploits CVE-2026-41940 against targets in Syria from evil[.]example"
    new, ids = links.objects(text, [SYRIA])
    types = sorted(o.type for o in new)
    assert types == ["domain-name", "vulnerability"]
    vuln = next(o for o in new if o.type == "vulnerability")
    assert vuln.id == pycti.Vulnerability.generate_id("CVE-2026-41940")
    assert ids == [vuln.id, next(o.id for o in new if o.type == "domain-name"), SYRIA.id]


def test_same_observable_twice_is_one_link_and_nothing_found_is_empty():
    new, ids = links.objects("evil[.]example and evil[.]example", [])
    assert len(new) == 1 and len(ids) == 1
    assert links.objects("a vendor blog about hiring", [SYRIA]) == ([], [])
