from connector_telegram.match import hits
from hex_common.watchlist import Term

DOMAIN = Term("domain", "example.com")
EMAIL = Term("email", "ceo@example.com")
ORG = Term("organization", "Acme")


def test_domain_and_subdomains_match():
    assert hits("dump of mail.example.com users", [DOMAIN]) == [DOMAIN]
    assert hits("see EXAMPLE.COM.", [DOMAIN]) == [DOMAIN]
    assert hits("https://vpn.example.com/login", [DOMAIN]) == [DOMAIN]


def test_longer_or_lookalike_domains_do_not_match():
    assert hits("notexample.com", [DOMAIN]) == []
    assert hits("example.com.evil.net", [DOMAIN]) == []
    assert hits("example.community", [DOMAIN]) == []


def test_email_exact_any_case():
    assert hits("creds: CEO@example.com:hunter2", [EMAIL]) == [EMAIL]
    assert hits("xceo@example.com", [EMAIL]) == []


def test_words_match_whole_words_only():
    assert hits("acme leaked again", [ORG]) == [ORG]
    assert hits("acmesoft leaked again", [ORG]) == []


def test_arabic_keyword_matches_as_a_word():
    syria = Term("keyword", "\u0633\u0648\u0631\u064a\u0627")
    text = f"\u0627\u062e\u062a\u0631\u0627\u0642 {syria.value} today"
    assert hits(text, [syria]) == [syria]
    assert hits("\u0633\u0648\u0631\u064a\u0627\u0646", [syria]) == []


def test_empty_term_never_matches():
    assert hits("anything", [Term("keyword", " ")]) == []
