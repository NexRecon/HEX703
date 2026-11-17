from hex_common.textmatch import cve_ids, hits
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
    assert hits(
        "\u0627\u062e\u062a\u0631\u0627\u0642 \u0633\u0648\u0631\u064a\u0627 \u0627\u0644\u064a\u0648\u0645",  # noqa: E501 (Arabic as escapes)
        [syria],
    ) == [syria]


SYRIA = Term("keyword", "\u0633\u0648\u0631\u064a\u0627")


def test_arabic_joined_particles_match():
    for text in (
        "\u0648\u0633\u0648\u0631\u064a\u0627",
        "\u0628\u0633\u0648\u0631\u064a\u0627",
        "\u0644\u0633\u0648\u0631\u064a\u0627",
        "\u0641\u0633\u0648\u0631\u064a\u0627",
        "\u0643\u0633\u0648\u0631\u064a\u0627",
        "\u0648\u0628\u0633\u0648\u0631\u064a\u0627",
    ):
        assert hits(
            f"\u062e\u0628\u0631 \u0639\u0646 {text} \u0627\u0644\u064a\u0648\u0645", [SYRIA]
        ) == [SYRIA], text


def test_arabic_adjective_and_plural_forms_match():
    for text in (
        "\u0633\u0648\u0631\u064a",
        "\u0633\u0648\u0631\u064a\u0629",
        "\u0627\u0644\u0633\u0648\u0631\u064a\u0629",
        "\u0627\u0644\u0633\u0648\u0631\u064a",
        "\u0627\u0644\u0633\u0648\u0631\u064a\u064a\u0646",
        "\u0648\u0627\u0644\u0633\u0648\u0631\u064a\u0648\u0646",
        "\u0644\u0644\u0633\u0648\u0631\u064a\u064a\u0646",
    ):
        assert hits(text, [SYRIA]) == [SYRIA], text


def test_arabic_spelling_variants_match():
    assert hits("\u0633\u064f\u0648\u0631\u0650\u064a\u064e\u0627", [SYRIA]) == [
        SYRIA
    ]  # diacritics
    assert hits("\u0633\u0640\u0648\u0631\u064a\u0640\u0627", [SYRIA]) == [SYRIA]  # tatweel
    assert hits("\u0633\u0648\u200b\u0631\u064a\u0627", [SYRIA]) == [SYRIA]  # zero-width space
    hama = Term("keyword", "\u062d\u0645\u0627\u0629")
    assert hits("\u0642\u0635\u0641 \u0641\u064a \u062d\u0645\u0627\u0647", [hama]) == [
        hama
    ]  # taa marbuta written as haa
    assert hits("\u0628\u062d\u0645\u0627\u0629", [hama]) == [hama]


def test_arabic_term_with_article():
    assad = Term("person", "\u0627\u0644\u0623\u0633\u062f")
    for text in (
        "\u0627\u0644\u0627\u0633\u062f",
        "\u0648\u0627\u0644\u0623\u0633\u062f",
        "\u0628\u0627\u0644\u0623\u0633\u062f",
        "\u0644\u0644\u0623\u0633\u062f",
    ):
        assert hits(text, [assad]) == [assad], text
    assert hits("\u0623\u0633\u062f", [assad]) == []  # without the article it is just "lion"


def test_arabic_look_alikes_do_not_match():
    assert hits("\u0645\u0633\u0648\u0631\u064a\u0627", [SYRIA]) == []  # not a particle
    assert hits("\u0633\u0648\u0631\u064a\u0627\u0644\u064a\u0647", [SYRIA]) == []  # longer word
    assert (
        hits("\u062d\u0645\u0627\u064a\u0629", [Term("keyword", "\u062d\u0645\u0627\u0629")]) == []
    )  # "protection", not Hama


def test_multi_word_terms_allow_any_spacing():
    army = Term(
        "organization", "\u0627\u0644\u062c\u064a\u0634 \u0627\u0644\u0633\u0648\u0631\u064a"
    )
    assert hits(
        "\u0628\u064a\u0627\u0646 \u0648\u0627\u0644\u062c\u064a\u0634  \u0627\u0644\u0633\u0648\u0631\u064a",  # noqa: E501 (Arabic as escapes)
        [army],
    ) == [army]
    assert hits("Acme\n Corp", [Term("organization", "Acme Corp")]) != []


def test_zero_width_characters_cannot_hide_a_latin_term():
    assert hits("ac\u200bme leaked", [ORG]) == [ORG]


def test_empty_term_never_matches():
    assert hits("anything", [Term("keyword", " ")]) == []


def test_cve_ids_once_in_order_any_case_and_through_hidden_characters():
    text = "see cve-2026-41940, CVE-2025-1234\u200b5 and CVE-2026-41940 again"
    assert cve_ids(text) == ["CVE-2026-41940", "CVE-2025-12345"]
    assert cve_ids("CVE-" + "".join(chr(0x660 + int(d)) for d in "2026") + "-41940") == [
        "CVE-2026-41940"
    ]


def test_not_cve_ids():
    assert cve_ids("XCVE-2026-1234 CVE-2026-12 CVE-26-12345 CVE-2026-1234567890") == []
