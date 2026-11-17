from connector_report_links.extract import indicators, refang

MD5, SHA1, SHA256 = "d41d8cd98f00b204e9800998ecf8427e", "a" * 40, "B" * 64


def test_hashes_by_length_lower_case_once():
    f = indicators(f"md5 {MD5}, sha1 {SHA1}; sha256 {SHA256} and again {MD5}")
    assert f.hashes == {"MD5": [MD5], "SHA-1": [SHA1], "SHA-256": [SHA256.lower()]}


def test_hex_inside_longer_hex_is_not_a_hash():
    assert indicators("x" + "a" * 50 + "y").hashes == {}


def test_defanged_network_indicators_are_taken():
    f = indicators("C2 at hxxps://evil[.]example/path, evil2[.]example and 8.8.8[.]8 (beacon)")
    assert f.urls == ["https://evil.example/path"]
    assert f.domains == ["evil2.example"]
    assert f.ipv4 == ["8.8.8.8"]


def test_plain_links_and_private_addresses_are_left_alone():
    f = indicators("See https://www.cisa.gov/advisory and microsoft.com; lab host 10.0.0[.]5")
    assert (f.urls, f.domains, f.ipv4) == ([], [], [])


def test_refang_forms():
    assert refang("hxxp[:]//a[dot]example(.)org/x.") == "http://a.example.org/x"
