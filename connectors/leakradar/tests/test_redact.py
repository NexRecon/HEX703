import pytest

from connector_leakradar.redact import redact, snippet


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
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----", "MIIEow"),
        ("-----BEGIN PRIVATE KEY-----\nMIIEow cut off", "MIIEow"),
    ],
)
def test_secrets_are_removed(text, secret):
    assert secret not in redact(text)


def test_emails_are_masked_and_plain_text_kept():
    assert redact("contact ceo@corp.example now") == "contact c***@corp.example now"
    plain = "Selling basic access to corp.example, 12:30 today, price 500$. Contact: seller01"
    assert redact(plain) == plain


def test_snippet_is_one_line_and_never_cuts_a_secret_in_half():
    text = "x " * 10 + "jdoe@corp.example:Summer2026!"
    out = snippet(text, 30)
    assert "\n" not in out and "Summer" not in out and len(out) <= 30
    assert snippet("short\n\ttext", 30) == "short text"
