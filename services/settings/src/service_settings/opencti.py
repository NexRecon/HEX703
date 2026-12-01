"""The settings page's calls to OpenCTI, always with the signed-in user's own token (#34).

Nothing here holds a token: `api` is a pycti client built for one user's session, so OpenCTI
applies that user's rights to every read and write.
"""

import requests

from hex_common.watchlist import KINDS, WATCH_LABEL

_ME = "query Me { me { id name user_email capabilities { name } groups { edges { node { name } } } } }"  # noqa: E501
# Who may do what beyond the watchlist (#195): membership of these OpenCTI groups, which an
# OpenCTI admin manages (Settings > Security > Groups). Admins (BYPASS) may do everything.
GROUPS = {"search": "HEX703 Search", "reveal": "HEX703 Reveal", "spend": "HEX703 Spend",
          "budget": "HEX703 Budget"}  # fmt: skip

_TERMS = """query SettingsTerms($filters: FilterGroup, $after: ID) {
  stixCoreObjects(first: 500, after: $after, filters: $filters, orderBy: created_at,
                  orderMode: desc) {
    edges { node { id entity_type representative { main } objectLabel { id value } } }
    pageInfo { endCursor hasNextPage }
  }
}"""
_TERM_FILTERS = {
    "mode": "and",
    "filterGroups": [],
    "filters": [
        {"key": ["objectLabel"], "values": [WATCH_LABEL]},
        {"key": ["entity_type"], "values": list(KINDS)},
    ],
}

_LABEL = """query SettingsLabel($filters: FilterGroup) {
  labels(first: 10, filters: $filters) { edges { node { id value } } }
}"""
_LABEL_ADD = "mutation SettingsLabelAdd($v: String!) { labelAdd(input: {value: $v}) { id value } }"
_REF_ADD = """mutation SettingsRefAdd($id: ID!, $to: StixRef!) {
  stixCoreObjectEdit(id: $id) {
    relationAdd(input: {toId: $to, relationship_type: "object-label"}) { id }
  }
}"""
_REF_DELETE = """mutation SettingsRefDelete($id: ID!, $to: StixRef!) {
  stixCoreObjectEdit(id: $id) {
    relationDelete(toId: $to, relationship_type: "object-label") { id }
  }
}"""


class OpenCTIError(Exception):
    """OpenCTI refused or failed; the message is OpenCTI's own, shown to the user.
    `unreachable`: OpenCTI did not answer at all (down, restarting), not a refusal (#198)."""

    def __init__(self, message: str, unreachable: bool = False):
        super().__init__(message)
        self.unreachable = unreachable


def _message(e: Exception) -> str:
    """OpenCTI's own message from a pycti error (it raises ValueError({... error_message ...}))."""
    arg = e.args[0] if e.args else e
    if isinstance(arg, dict):
        return str(arg.get("error_message") or arg.get("message") or arg)
    return str(arg)


def _q(api, query: str, variables: dict | None = None) -> dict:
    try:
        answer = api.query(query, variables or {})
    except Exception as e:  # pycti raises on a refused or failed call
        raise OpenCTIError(_message(e), isinstance(e, requests.RequestException)) from None
    if answer.get("errors"):
        raise OpenCTIError(answer["errors"][0].get("message", "OpenCTI error"))
    return answer["data"]


def me(api) -> dict:
    return _q(api, _ME)["me"]


def is_admin(user: dict) -> bool:
    """OpenCTI's administrators hold BYPASS (all rights); the Setup tab is theirs only."""
    return any(c.get("name") == "BYPASS" for c in user.get("capabilities") or [])


def roles(user: dict) -> frozenset[str]:
    """An admin: "admin" and every role. Else the roles of the GROUPS the user is in."""
    if is_admin(user):
        return frozenset({"admin", *GROUPS})
    names = {
        (e.get("node") or {}).get("name") for e in (user.get("groups") or {}).get("edges") or []
    }
    return frozenset(r for r, g in GROUPS.items() if g in names)


def terms(api) -> list[dict]:
    """[{id, kind, value, labels: {value: id}}], newest first."""
    found, after = [], None
    while True:
        page = _q(api, _TERMS, {"filters": _TERM_FILTERS, "after": after})["stixCoreObjects"]
        for e in page["edges"]:
            n = e["node"]
            found.append({"id": n["id"], "kind": KINDS[n["entity_type"]],
                          "value": n["representative"]["main"],
                          "labels": {x["value"]: x["id"] for x in n["objectLabel"]}})  # fmt: skip
        if not page["pageInfo"]["hasNextPage"]:
            return found
        after = page["pageInfo"]["endCursor"]


def label_id(api, value: str) -> str:
    """The label's id, created if missing. Creating one needs "Manage labels" in OpenCTI; without
    it, OpenCTI refuses and the page says so (an admin can create the label once)."""
    flt = {"mode": "and", "filterGroups": [],
           "filters": [{"key": ["value"], "values": [value]}]}  # fmt: skip
    for e in _q(api, _LABEL, {"filters": flt})["labels"]["edges"]:
        if e["node"]["value"].lower() == value.lower():
            return e["node"]["id"]
    return _q(api, _LABEL_ADD, {"v": value})["labelAdd"]["id"]


def relabel(api, obj_id: str, add: set[str], remove: dict[str, str]) -> None:
    """Add labels (by value) to the object and remove others ({value: label id})."""
    for value in sorted(add):
        _q(api, _REF_ADD, {"id": obj_id, "to": label_id(api, value)})
    for _, lid in sorted(remove.items()):
        _q(api, _REF_DELETE, {"id": obj_id, "to": lid})


def add_term(api, entity_type: str, value: str) -> str:
    """Create (or find) the object for a new term, labelled hex-watch. Returns its id."""
    watch = [label_id(api, WATCH_LABEL)]
    observable = {"Domain-Name": "domain-name", "Email-Addr": "email-addr", "Text": "text"}
    try:
        if entity_type in observable:
            o = api.stix_cyber_observable.create(
                observableData={"type": observable[entity_type], "value": value}, objectLabel=watch
            )
        elif entity_type == "Software":
            o = api.stix_cyber_observable.create(
                observableData={"type": "software", "name": value}, objectLabel=watch
            )
        elif entity_type in ("Organization", "Individual"):
            o = api.identity.create(type=entity_type, name=value, objectLabel=watch)
        else:  # Tool
            o = api.tool.create(name=value, objectLabel=watch)
    except Exception as e:  # pycti raises on a refused mutation
        raise OpenCTIError(_message(e)) from None
    if not o or not o.get("id"):
        raise OpenCTIError("OpenCTI did not create the object (your rights?)")
    # an object that already existed keeps its labels: make sure hex-watch is on it
    relabel(api, o["id"], {WATCH_LABEL}, {})
    return o["id"]


def unwatch(api, obj_id: str, labels: dict[str, str]) -> None:
    """Take the term off the watchlist: remove hex-watch and its rule labels; keep the object."""
    from service_settings.rules import is_rule

    drop = {v: i for v, i in labels.items() if v.lower() == WATCH_LABEL or is_rule(v)}
    relabel(api, obj_id, set(), drop)
