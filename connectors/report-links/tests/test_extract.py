import time

from connector_report_links.extract import indicators, refang

MD5, SHA1, SHA256 = "d41d8cd98f00b204e9800998ecf8427e", "a" * 40, "B" * 64
IOC = "Indicators of compromise:"


def test_hashes_by_length_lower_case_once_when_the_text_talks_about_indicators():
    f = indicators(f"{IOC} md5 {MD5}, sha1 {SHA1}; sha256 {SHA256} and again {MD5}")
    assert f.hashes == {"MD5": [MD5], "SHA-1": [SHA1], "SHA-256": [SHA256.lower()]}


def test_hex_runs_are_not_hashes_without_indicator_talk_or_inside_words():
    assert indicators(f"Fixed upstream in commit {'c0ffee' * 6 + 'abcd'}.").hashes == {}
    assert indicators(f"{IOC} serial " + "1" * 32).hashes == {}  # decimal, no a-f
    assert indicators(f"{IOC} g{MD5}z").hashes == {}  # part of a longer word
    assert indicators("x" + "a" * 50 + "y hash").hashes == {}


def test_defanged_network_indicators_are_taken():
    f = indicators("C2 at hxxps://evil[.]example/path, evil2[.]example and 8.8.8[.]8 (beacon)")
    assert f.urls == ["https://evil.example/path"]
    assert f.domains == ["evil2.example"]
    assert f.ipv4 == ["8.8.8.8"]


def test_host_with_path_ip_with_port_and_file_names():
    f = indicators("drops payload[.]exe from evil[.]example/a.php via 8.8.4[.]4:8443")
    assert f.urls == ["http://evil.example/a.php"]
    assert f.ipv4 == ["8.8.4.4"]
    assert f.domains == []  # payload.exe is a file, not a domain


def test_plain_links_and_private_addresses_are_left_alone():
    f = indicators("See https://www.cisa.gov/advisory and microsoft.com; lab host 10.0.0[.]5")
    assert (f.urls, f.domains, f.ipv4) == ([], [], [])


def test_refang_forms():
    assert refang("hxxp[:]//a[dot]example(.)org/x.") == "http://a.example.org/x"


def test_long_unbroken_text_stays_fast():
    start = time.monotonic()
    indicators("hash " + "a" * 100_000 + " " + "b[.]" * 20_000)
    assert time.monotonic() - start < 2


def test_indicators_in_brackets_and_domains_with_a_port():
    f = indicators("See (evil[.]com) and (hxxp://evil[.]com:8080/gate.php) or [bad[.]org:443].")
    assert f.domains == ["evil.com", "bad.org"]
    assert f.urls == ["http://evil.com:8080/gate.php"]
    assert refang("hxxps://en[.]example/wiki/A_(b)") == "https://en.example/wiki/A_(b)"


def test_hash_after_a_label_with_colon_or_equals():
    f = indicators("IOCs: SHA256:" + "c" * 64 + " md5=" + "d" * 32)
    assert f.hashes == {"SHA-256": ["c" * 64], "MD5": ["d" * 32]}


def test_long_tail_of_closing_brackets_stays_fast():
    start = time.monotonic()
    assert refang("x[.]" + ")" * 1_000_000) == "x"
    assert refang("x[.]" + "]." * 500_000) == "x"
    assert time.monotonic() - start < 2
