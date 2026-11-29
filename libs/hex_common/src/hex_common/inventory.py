"""What we set up inside OpenCTI, listed before and after an upgrade to prove it was kept (#165).

An upgrade replaces OpenCTI's images and keeps its database, so dashboards, labels, users,
groups, connectors and our reports should all survive. take() lists them; compare() says what
was removed or shrank (a problem) and what was added or grew (information: data keeps coming).

uv run python -m hex_common.inventory save before.json   # needs OPENCTI_URL, OPENCTI_TOKEN_FILE
uv run python -m hex_common.inventory compare before.json  # exit 1: lost; 2: could not run
deploy/inventory.sh wraps both on the server (docs/runbook.md, Upgrade OpenCTI).
"""

import base64
import hashlib
import json
import sys
from datetime import UTC, datetime

# Lists compared item by item. Each node is turned into one line by LINES below.
_QUERY = """query HexInventory {
  about { version }
  workspaces(first: 500) { edges { node { name type manifest } } pageInfo { hasNextPage } }
  groups(first: 500) { edges { node { name default_dashboard { name } } } pageInfo { hasNextPage } }
  roles(first: 500) { edges { node { name } } pageInfo { hasNextPage } }
  connectors { name connector_type }
  streamCollections(first: 100) { edges { node { name } } pageInfo { hasNextPage } }
  retentionRules(first: 100) { edges { node { name } } pageInfo { hasNextPage } }
  triggersKnowledge(first: 500) { edges { node { name } } pageInfo { hasNextPage } }
}"""
# Labels (feeds add them daily) and users are read page by page.
_LABELS = """query HexInventoryLabels($after: ID) {
  labels(first: 1000, after: $after) {
    edges { node { id value } }
    pageInfo { endCursor hasNextPage }
  }
}"""
_USERS = """query HexInventoryUsers($after: ID) {
  users(first: 500, after: $after) {
    edges { node { user_email groups { edges { node { name } } } } }
    pageInfo { endCursor hasNextPage }
  }
}"""
_COUNT = """query HexInventoryCount($filters: FilterGroup) {
  stixCoreObjectsNumber(filters: $filters) { total }
}"""
_COUNT_SAMPLE = {"mode": "and", "filterGroups": [], "filters": [  # for compat/manifest.json
    {"key": ["entity_type"], "values": ["Report"], "operator": "eq", "mode": "or"}]}  # fmt: skip

TYPES = ("Report", "Note", "Vulnerability", "Intrusion-Set", "Malware", "Indicator")
OUR_LABELS = ("leakradar", "dark-web", "telegram", "hex-alert", "hex-watch", "asset-match",
              "exploit-public")  # fmt: skip
PROBLEMS = ("removed", "shrank")


def _edges(data: dict, key: str) -> list[dict]:
    return [e["node"] for e in data[key]["edges"]]


def _widgets(manifest: str | None) -> int:
    """Widgets in a dashboard; OpenCTI stores the manifest as base64 JSON (sometimes with -)."""
    raw = (manifest or "").replace("-", "+")
    try:
        return len(json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))["widgets"])
    except (ValueError, KeyError, TypeError):
        return 0


def _dashboard(w: dict) -> str:
    sha = hashlib.sha1((w["manifest"] or "").encode()).hexdigest()[:10]
    return f"{w['type']}: {w['name']} ({_widgets(w['manifest'])} widgets, {sha})"


LINES = {
    "dashboards": lambda d: [_dashboard(w) for w in _edges(d, "workspaces")],
    "labels": lambda d: [n["value"] for n in _edges(d, "labels")],
    "users": lambda d: [
        n["user_email"] + ": " + ", ".join(sorted(g["node"]["name"] for g in n["groups"]["edges"]))
        for n in _edges(d, "users")
    ],  # fmt: skip
    "groups": lambda d: [
        n["name"]
        + (f" (home: {n['default_dashboard']['name']})" if n.get("default_dashboard") else "")
        for n in _edges(d, "groups")
    ],  # fmt: skip
    "roles": lambda d: [n["name"] for n in _edges(d, "roles")],
    "connectors": lambda d: [f"{c['name']} ({c['connector_type']})" for c in d["connectors"]],
    "live streams": lambda d: [n["name"] for n in _edges(d, "streamCollections")],
    "retention rules": lambda d: [n["name"] for n in _edges(d, "retentionRules")],
    "notification triggers": lambda d: [n["name"] for n in _edges(d, "triggersKnowledge")],
}


def _query(api, query: str, variables: dict | None = None) -> dict:
    answer = api.query(query, variables or {})
    if answer.get("errors"):
        raise RuntimeError(answer["errors"][0].get("message", "OpenCTI error"))
    return answer["data"]


def _all(api, query: str, key: str) -> dict:
    """Every page of one connection, as {key: {"edges": [...]}}."""
    edges, after = [], None
    while True:
        page = _query(api, query, {"after": after})[key]
        edges += page["edges"]
        if not page["pageInfo"]["hasNextPage"]:
            return {key: {"edges": edges}}
        after = page["pageInfo"]["endCursor"]


def take(api, now: datetime | None = None) -> dict:
    """The inventory, as JSON-ready data. `api` is a pycti OpenCTIApiClient (anything with
    .query); it must be an admin, since users, groups and roles are read. A list longer than
    its page fails loudly instead of being cut short (a cut list would hide what was lost)."""
    data = _query(api, _QUERY)
    full = [
        k
        for k, v in data.items()
        if isinstance(v, dict) and v.get("pageInfo", {}).get("hasNextPage")
    ]
    if full:
        raise RuntimeError(f"too many {', '.join(full)} to list in one page")
    data |= _all(api, _LABELS, "labels") | _all(api, _USERS, "users")

    def count(filters: list) -> int:
        fg = {"mode": "and", "filterGroups": [], "filters": filters}
        return _query(api, _COUNT, {"filters": fg})["stixCoreObjectsNumber"]["total"]

    counts = {t: count([{"key": ["entity_type"], "values": [t]}]) for t in TYPES}
    ids = {n["value"]: n["id"] for n in _edges(data, "labels")}
    for label in OUR_LABELS:
        if label in ids:
            counts["label " + label] = count([{"key": ["objectLabel"], "values": [ids[label]]}])
    return {
        "taken": (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "version": data["about"]["version"],
        "lists": {name: sorted(set(line(data))) for name, line in LINES.items()},
        "counts": counts,
    }


def compare(before: dict, after: dict) -> list[dict]:
    """Rows {section, status, detail}. status: same, changed (the version), removed, added,
    shrank, grew. Removed and shrank are problems (PROBLEMS)."""
    rows = []
    if before["version"] != after["version"]:
        rows.append({"section": "version", "status": "changed",
                     "detail": f"{before['version']} -> {after['version']}"})  # fmt: skip
    for name, old in before["lists"].items():
        new = set(after["lists"].get(name, []))
        gone, came = [x for x in old if x not in new], sorted(new - set(old))
        rows += [{"section": name, "status": "removed", "detail": x} for x in gone]
        rows += [{"section": name, "status": "added", "detail": x} for x in came]
        if not gone and not came:
            rows.append({"section": name, "status": "same", "detail": f"{len(old)} items"})
    for name, old in before["counts"].items():
        new = after["counts"].get(name, 0)
        status = "same" if new == old else "grew" if new > old else "shrank"
        rows.append({"section": name, "status": status, "detail": f"{old} -> {new}"})
    return rows


def main(argv: list[str] | None = None) -> int:
    import pycti

    from hex_common import settings

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] not in ("save", "compare"):
        print("usage: python -m hex_common.inventory save|compare <file, or - for stdout/stdin>")
        return 2
    api = pycti.OpenCTIApiClient(settings.get("OPENCTI_URL", "http://127.0.0.1:8080"),
                                 settings.secret("OPENCTI_TOKEN"), log_level="error")  # fmt: skip
    try:
        now = take(api)
    except Exception as e:  # could not run: 2, never 1 (1 means something was lost)
        print(f"inventory failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    if args[0] == "save":
        text = json.dumps(now, indent=1, ensure_ascii=False)
        if args[1] == "-":
            print(text)
        else:
            with open(args[1], "w", encoding="utf-8") as f:
                f.write(text + "\n")
        return 0
    with sys.stdin if args[1] == "-" else open(args[1], encoding="utf-8") as f:
        rows = compare(json.load(f), now)
    for r in rows:
        print(f"{r['status']:8} {r['section']}: {r['detail']}")
    lost = [r for r in rows if r["status"] in PROBLEMS]
    print(f"{len(lost)} problem(s)" if lost else "nothing was lost")
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main())
