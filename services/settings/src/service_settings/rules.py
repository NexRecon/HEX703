"""Watchlist rule labels from the settings form, and the label changes they need (D9, #34).

The page edits only the labels that are rules: `alert:<channel>`, `severity:<level>` and
`min-score:<0-100>`. Every other label on the object (hex-watch, analysts' own) is left as it is.
"""

from hex_common.watchlist import KINDS, SEVERITIES

RULE_PREFIXES = ("alert:", "severity:", "min-score:")
KIND_TYPES = {kind: entity for entity, kind in KINDS.items()}  # "domain" -> "Domain-Name"
MAX_VALUE = 200


class FormError(ValueError):
    """A form value the page refuses; the message is a locale key."""


def is_rule(label: str) -> bool:
    return label.strip().lower().startswith(RULE_PREFIXES)


def wanted(form: dict[str, list[str]], channels: list[str]) -> set[str]:
    """The rule labels the form asks for. `channels`: the configured channel names."""
    labels = {f"alert:{c}" for c in form.get("alert", []) if c in channels}
    severity = (form.get("severity") or ["medium"])[0]
    if severity not in SEVERITIES:
        raise FormError("settings.error.severity")
    if severity != "medium":  # medium is the default: no label needed
        labels.add(f"severity:{severity}")
    score = (form.get("min_score") or [""])[0].strip()
    if score:
        if not (score.isascii() and score.isdigit() and int(score) <= 100):
            raise FormError("settings.error.min_score")
        labels.add(f"min-score:{int(score)}")
    return labels


def changes(current: list[str], want: set[str], channels=None) -> tuple[set[str], set[str]]:
    """(labels to add, labels to remove): rule labels only, compared case-insensitively.
    With `channels` (the names the page knows), an alert:<channel> label for any other channel
    is kept: the form cannot show it, so a save must not remove it (#198, F30)."""
    known = None if channels is None else {c.lower() for c in channels}

    def unseen(x: str) -> bool:
        low = x.strip().lower()
        return known is not None and low.startswith("alert:") and low[6:] not in known

    have = {x for x in current if is_rule(x) and not unseen(x)}
    have_lower = {x.lower() for x in have}
    want_lower = {w.lower() for w in want}
    add = {x for x in want if x.lower() not in have_lower}
    remove = {x for x in have if x.lower() not in want_lower}
    return add, remove


def new_term(form: dict[str, list[str]]) -> tuple[str, str]:
    """(OpenCTI entity type, value) for a new watchlist term."""
    kind = (form.get("kind") or [""])[0]
    value = (form.get("value") or [""])[0].strip()
    if kind not in KIND_TYPES:
        raise FormError("settings.error.kind")
    if not value or len(value) > MAX_VALUE or any(c in value for c in "\r\n\t"):
        raise FormError("settings.error.value")
    return KIND_TYPES[kind], value
