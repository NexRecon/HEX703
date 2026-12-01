import pycti

from connector_telegram import stix
from connector_telegram.chats import Chat
from hex_common.watchlist import Term

CHANNEL, SYRIA, TURKEY = (
    f"{t}--00000000-0000-4000-8000-00000000000{n}"
    for t, n in (("channel", 1), ("location", 2), ("location", 3))
)
CHAT = Chat(CHANNEL, "syrian group", "syrian_group", (SYRIA,))
TERMS = [Term("domain", "example.com")]


def test_cve_ids_found_once_any_case_and_through_hidden_characters():
    text = "exploit for cve-2026-41940 and CVE-2026-41940, also CVE-2025-1234\u200b5"
    assert [v.name for v in stix.vulnerabilities(text)] == ["CVE-2026-41940", "CVE-2025-12345"]


def test_cve_written_with_arabic_indic_digits_is_the_same_cve():
    text = "CVE-" + "".join(chr(0x660 + int(d)) for d in "2026") + "-41940"
    assert [v.name for v in stix.vulnerabilities(text)] == ["CVE-2026-41940"]


def test_not_cve_ids():
    assert stix.vulnerabilities("XCVE-2026-1234 CVE-2026-12 CVE-26-12345 CVE-2026-1234567890") == []


def test_vulnerability_id_is_the_one_opencti_gives_the_cve():
    (v,) = stix.vulnerabilities("CVE-2026-41940")
    assert v.id == pycti.Vulnerability.generate_id("CVE-2026-41940")


def test_report_contains_channel_its_country_named_countries_and_cves():
    r = stix.report(CHAT, 5, "2026-11-17T09:00:00Z", "example.com hit, CVE-2026-41940", TERMS,
                    [TURKEY, SYRIA])  # fmt: skip
    (v,) = stix.vulnerabilities("CVE-2026-41940")
    assert r.object_refs == [CHANNEL, SYRIA, TURKEY, v.id]


def test_bundle_lists_each_object_once():
    objects = stix.vulnerabilities("CVE-2026-41940") * 2
    assert stix.bundle(objects).count('"type": "vulnerability"') == 1


def test_report_is_tlp_amber_and_its_id_is_the_one_used_before_the_marking():
    r = stix.report(CHAT, 5, "2026-11-17T09:00:00Z", "example.com", TERMS)
    assert r.object_marking_refs == ["marking-definition--f88d31f6-486f-44da-b317-01333bde0b82"]
    assert r.id == "report--60512ccc-d886-5ef9-9cef-08ec5aded21e"
    assert r.description == "example.com\n\nWatchlist match: domain 'example.com'."
