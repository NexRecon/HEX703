"""Replace secret values in LeakRadar items the moment they arrive (#12).

Ported from hex-platform pipeline/app/redaction.py (D8). client.run_items applies it, so
no later code (mapping, logs, errors) ever holds a password. A redacted key is kept with
the value "[redacted]", so "a password exists" stays visible.
"""

REDACTED = "[redacted]"

SECRET_KEYS = {
    "password", "passwd", "pwd", "pass", "plaintext_password", "password_hash",
    "secret", "client_secret", "api_key", "apikey", "api_token", "access_token",
    "refresh_token", "token", "authorization", "auth", "credentials",
    "cookie", "cookies", "session", "session_id", "sessionid",
    "private_key", "privatekey", "ssh_key", "pem",
    "credit_card", "card_number", "cardnumber", "cvv", "cvc", "pin", "otp",
    "iban", "account_number", "ssn", "national_id",
    # LeakRadar fields that carry raw leaked lines or file contents
    "line", "raw_line", "combo", "combolist_line", "stealer_line",
    "text", "content", "body", "part", "block",
}  # fmt: skip
# Any key containing one of these is a secret too ("user_password", "smtp-passwd").
SECRET_SUBSTRINGS = ("password", "passwd", "secret", "api_key", "apikey", "private_key")
# Keys that describe a secret without being one; checked first.
NOT_SECRET_KEYS = {"password_strength", "password_length", "has_password"}


def is_secret(key: str) -> bool:
    k = key.strip().lower()
    if k in NOT_SECRET_KEYS:
        return False
    return k in SECRET_KEYS or any(s in k for s in SECRET_SUBSTRINGS)


def redact(node):
    """A copy of `node` with every secret value replaced, at any depth."""
    if isinstance(node, dict):
        return {
            k: REDACTED if is_secret(str(k)) and v not in (None, "", [], {}) else redact(v)
            for k, v in node.items()
        }
    if isinstance(node, list):
        return [redact(v) for v in node]
    return node
