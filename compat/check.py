"""Check that a running OpenCTI still offers every GraphQL operation we use (compat/README.md).

Each operation in manifest.json is validated against the server's own schema (introspection):
a renamed or removed type, field, argument or input field fails. Queries are also run, so a
filter key the server stopped accepting fails too. Mutations are never run.

usage: OPENCTI_URL=http://127.0.0.1:8080 OPENCTI_TOKEN_FILE=<file> uv run compat/check.py
Exit: 0 all pass, 1 something failed, 2 cannot reach or read the server.
"""

import importlib
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

from graphql import (
    GraphQLSchema,
    OperationDefinitionNode,
    OperationType,
    build_client_schema,
    get_introspection_query,
    parse,
    validate,
)
from graphql.execution.values import get_variable_values

from hex_common.settings import SettingsError, secret

MANIFEST = Path(__file__).with_name("manifest.json")


def resolve(value):
    """A "module:attribute" string names a value in our code, so the check uses the real thing."""
    if isinstance(value, str) and (
        m := re.fullmatch(r"((?:hex|connector|service)_[\w.]+):(\w+)", value)
    ):
        return getattr(importlib.import_module(m[1]), m[2])
    return value


def operations(manifest: dict) -> list[dict]:
    out = []
    for op in manifest["operations"]:
        query = resolve(op["python"]) if "python" in op else op["query"]
        variables = {k: resolve(v) for k, v in op.get("variables", {}).items()}
        out.append({"name": op["name"], "query": query, "variables": variables})
    return out


def check(schema: GraphQLSchema, op: dict, run) -> list[str]:
    """Problems with one operation; [] when it is fine. `run(query, variables)` returns errors."""
    try:
        doc = parse(op["query"])
    except Exception as e:  # a GraphQLSyntaxError, said plainly
        return [f"does not parse: {e.message}"]
    errors = [e.message for e in validate(schema, doc)]
    if errors:
        return errors
    (definition,) = [d for d in doc.definitions if isinstance(d, OperationDefinitionNode)]
    coerced = get_variable_values(schema, definition.variable_definitions or [], op["variables"])
    if isinstance(coerced, list):
        return [e.message for e in coerced]
    if definition.operation == OperationType.QUERY:
        return run(op["query"], op["variables"])
    return []


def client(url: str, token: str):
    def post(query: str, variables: dict) -> dict:
        req = urllib.request.Request(
            url.rstrip("/") + "/graphql",
            data=json.dumps({"query": query, "variables": variables}).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)

    return post


def main() -> int:
    url = os.environ.get("OPENCTI_URL", "http://127.0.0.1:8080")
    try:
        post = client(url, secret("OPENCTI_TOKEN"))
        intro = post(get_introspection_query(), {})
        schema = build_client_schema(intro["data"])
        version = post("{ about { version } }", {})["data"]["about"]["version"]
    except (SettingsError, OSError, KeyError, TypeError, ValueError) as e:
        print(f"cannot read the schema from {url}: {e}", file=sys.stderr)
        return 2

    def run(query, variables):
        return [e["message"] for e in post(query, variables).get("errors") or []]

    print(f"OpenCTI {version} at {url}")
    failed = 0
    for op in operations(json.loads(MANIFEST.read_text())):
        try:
            problems = check(schema, op, run)
        except (OSError, ValueError, KeyError) as e:  # HTTP error, timeout, bad JSON
            problems = [f"server call failed: {e}"]
        failed += bool(problems)
        print(f"{'FAIL' if problems else 'ok  '} {op['name']}")
        for p in problems:
            print(f"     {p}")
    print(f"{failed} failed" if failed else "all operations ok")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
