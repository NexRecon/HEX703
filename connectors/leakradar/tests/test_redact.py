import pytest

from connector_leakradar.redact import redact, snippet

KEY = "PRIVATE " + "KEY"  # split so secret scanners do not flag the test itself
AR_PASSWORD = "\u0643\u0644\u0645\u0629 \u0627\u0644\u0645\u0631\u0648\u0631"  # kalimat al-murur
AR_SECRET = "\u0643\u0644\u0645\u0647 \u0627\u0644\u0633\u0631"  # kalimah al-sirr (ha form)
AR_BASWARD = "\u0628\u0627\u0633\u0648\u0631\u062f"  # basward


@pytest.mark.parametrize(
    "text, secret",
    [
        ("dump: jdoe@corp.example:Summer2026!", "Summer2026"),
        ("admin@corp.example | Pa55word", "Pa55word"),
        ("https://vpn.corp.example/login:jdoe:Summer2026!", "Summer2026"),
        ("vpn.corp.example:8443:admin:Summer2026!", "Summer2026"),
        ("login at https://jdoe:Hunter2@corp.example/x", "Hunter2"),
        ("Password: Hunter2", "Hunter2"),
        ("pwd=Hunter2;", "Hunter2"),
        ("api_key=sk_live_abc", "sk_live_abc"),
        ("Authorization: Bearer abcdef", "abcdef"),
        ("Authorization: Basic am9objpwdw", "am9objpwdw"),
        ("curl -H bearer xyz123", "xyz123"),
        ("hash 5f4dcc3b5aa765d61d8327deb882cf99 cracked", "5f4dcc3b5aa765d61d8327deb882cf99"),
        (f"-----BEGIN RSA {KEY}-----\nMIIEow\n-----END RSA {KEY}-----", "MIIEow"),
        (f"-----BEGIN {KEY}-----\nMIIEow cut off", "MIIEow"),
        (f"-----BEGIN PGP {KEY} BLOCK-----\nlQOY/Bz\n-----END PGP {KEY} BLOCK-----", "lQOY"),
        ("passwords: Hunter2", "Hunter2"),
        ("the password is Hunter2", "Hunter2"),
        ('pass : "my secret phrase"', "secret phrase"),
        ("jdoe@corp.example,Summer2026!", "Summer2026"),
        ("jdoe@corp.example Summer2026!", "Summer2026"),
        ("jdoe:Hunter2@corp.example", "Hunter2"),
        # #142: Arabic password words (by code point), other separators, multi-word values
        (AR_PASSWORD + ": Hunter2", "Hunter2"),
        (AR_SECRET + " = Hunter2", "Hunter2"),
        (AR_BASWARD + ": Hunter2", "Hunter2"),
        ("password - Hunter2", "Hunter2"),
        ("password / Hunter2", "Hunter2"),
        ("login admin / Hunter2", "Hunter2"),
        ("user: admin | Hunter2", "Hunter2"),
        ("Password: my secret phrase", "secret phrase"),
        ("password\uff1aHunter2", "Hunter2"),  # full-width colon
    ],
)
def test_secrets_are_removed(text, secret):
    assert secret not in redact(text)


def test_emails_are_masked_and_plain_text_kept():
    assert redact("contact ceo@corp.example now") == "contact c***@corp.example now"
    plain = "Selling basic access to corp.example, 12:30 today, price 500$. Contact: seller01"
    assert redact(plain) == plain
    for kept in [
        "https://forum.example/t/selling-fresh-corp-example-vpn-access-2026",
        "Session: 2 starts at 10",
        "Version 1.2:beta:released",
        "mail jdoe@corp.example; thanks",
        "write to jdoe@corp.example now",
    ]:
        assert redact(kept) == kept.replace("jdoe@", "j***@")


def test_snippet_is_one_line_and_never_cuts_a_secret_in_half():
    text = "x " * 10 + "jdoe@corp.example:Summer2026!"
    out = snippet(text, 30)
    assert "\n" not in out and "Summer" not in out and len(out) <= 30
    assert snippet("short\n\ttext", 30) == "short text"


def test_a_password_value_stops_at_a_comma_and_keeps_the_rest():
    assert redact("password: Hunter2, then the price is 500$") == (
        "password: [redacted], then the price is 500$")  # fmt: skip
    ar = AR_PASSWORD + ": Hunter2\u060c " + "\u0627\u0644\u0633\u0639\u0631"  # , the price
    assert redact(ar) == AR_PASSWORD + ": [redacted]\u060c \u0627\u0644\u0633\u0639\u0631"
