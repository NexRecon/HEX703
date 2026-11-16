"""Risk score of a LeakRadar finding against the watchlist (D9, #12).

Ported from hex-platform pipeline/app/risk_engine.py (D8). Severity says how bad this kind
of finding is; relevance says how much of it is ours, and it multiplies, so a finding that
names nothing of ours keeps only a fraction of its severity:

    score = (severity weight * relevance + capped tag modifiers) * (0.6 + 0.4 * confidence)
"""

import re

SEVERITY_WEIGHT = {"info": 0, "low": 20, "medium": 45, "high": 70, "critical": 90}
LEVELS = ((85, "critical"), (65, "high"), (40, "medium"), (15, "low"), (0, "info"))

# How strongly a watchlist hit says the finding is ours, by term kind.
RELEVANCE = {
    "domain": 1.0, "email": 1.0,
    "person": 0.7, "organization": 0.7, "product": 0.7, "tool": 0.7,
    "keyword": 0.6,
}  # fmt: skip
NO_MATCH = 0.35

TAG_MODIFIERS = {
    "category:employees": 12,  # a corporate account is open
    "category:third_parties": 2,
    "category:customers": -12,  # mostly their risk
    "locked": -3,  # still LeakRadar's assertion, not seen by us
    "credential-leak": 10,
    "infostealer": 10,
    "initial-access": 12,
    "carding": 6,
}
TAG_RANGE = (-12, 12)  # tags nudge; they never carry a finding a whole band

# What a leaked file's name (file + its folder) says. First hit wins; capped at high,
# because nothing in a locked file has been read.
RAW_FILE_SIGNALS = (
    (("all passwords", "passwords", "password", "passwd", "login data", "logins",
      "credential", "account"), "high", ("credential-leak", "stored-passwords")),
    (("importantautofill", "autofill", "formhistory"), "high",
     ("credential-leak", "autofill-data")),
    (("cookie", "session"), "high", ("session-cookies",)),
    (("wallet", "metamask", "exodus", "electrum", "keystore"), "high", ("crypto-wallet",)),
    (("token", "discord", "telegram", "steam"), "high", ("session-tokens",)),
    (("cc.txt", "cards", "creditcard", "credit card", "bank"), "high",
     ("carding", "payment-cards")),
    (("ftp", "vpn", "rdp", "putty", "winscp", "filezilla", "openvpn", "ssh"), "high",
     ("initial-access", "remote-access")),
    (("history", "bookmark", "download"), "medium", ("browser-artifacts",)),
    (("screenshot", "screen.jpg", "screen.png", "desktop"), "medium", ("screenshot",)),
    (("userinformation", "information.txt", "system", "machineinfo", "processlist",
      "installedsoftware", "domaindetect", "software"), "medium", ("host-profile",)),
)  # fmt: skip
# A dated grab folder (RU_x_22.09.2026_23-08-31) marks a stealer-log device dump.
_STEALER_FOLDER = re.compile(r"\d{1,2}[._-]\d{1,2}[._-]\d{2,4}")
CATEGORY_SEVERITY = {"employees": "high", "third_parties": "medium", "customers": "medium"}


def raw_file_signal(entry_path: str) -> tuple[str, tuple]:
    scope = "/".join(entry_path.replace("\\", "/").strip("/").split("/")[-2:]).lower()
    for needles, severity, tags in RAW_FILE_SIGNALS:
        if any(n in scope for n in needles):
            return severity, tags
    return "medium", ()


def credential_severity(item: dict) -> str:
    severity = CATEGORY_SEVERITY.get(item.get("category") or "", "high")
    strength = item.get("password_strength")
    # unlocked and weak: an account that can be taken over now
    if item.get("unlocked") and isinstance(strength, int) and strength <= 1 and severity == "high":
        return "critical"
    return severity


def _domain_hit(host: str, domain: str) -> bool:
    host, domain = host.lower().rstrip("."), domain.lower().lstrip("*.")
    return host == domain or host.endswith("." + domain)


def relevance(values: list[str], text: str, terms) -> tuple[float, list[str]]:
    """Strongest watchlist evidence (not the sum) and the terms that matched."""
    best, hits, text = 0.0, [], text.lower()
    for t in terms:
        hit = False
        for v in values:
            v = v.lower()
            host = v.split("//")[-1].split("/")[0].split(":")[0].split("@")[-1]
            if t.kind == "domain" and _domain_hit(host, t.value):
                hit = True
            elif t.kind == "email" and v == t.value.lower():
                hit = True
        if t.kind not in ("domain", "email") and t.value.lower() in text:
            hit = True
        if hit:
            hits.append(f"{t.kind} '{t.value}'")
            best = max(best, RELEVANCE[t.kind])
    return (best, hits) if hits else (NO_MATCH, [])


def assess(severity: str, tags: list, confidence: int, values: list[str], text: str, terms):
    """-> (score 0-100, level, labels to add, reasons for the description)."""
    base = SEVERITY_WEIGHT[severity]
    rel, hits = relevance(values, text, terms)
    bonus = max(TAG_RANGE[0], min(TAG_RANGE[1], sum(TAG_MODIFIERS.get(t, 0) for t in tags)))
    score = max(0, min(100, round((base * rel + bonus) * (0.6 + 0.4 * confidence / 100))))
    level = next(name for floor, name in LEVELS if score >= floor)
    labels = [f"risk:{level}", f"severity:{severity}"] + (["asset-match"] if hits else [])
    reasons = (
        f"Score {score} ({level}): severity {severity} = {base}, "
        + (
            f"watchlist match {', '.join(hits)} (x{rel:g})"
            if hits
            else f"no watchlist match (x{rel:g})"
        )
        + f", tags {bonus:+d}, confidence {confidence}."
    )
    return score, level, labels, reasons
