import importlib.util
import json
import re
from pathlib import Path

from graphql import build_schema

here = Path(__file__).parent
spec = importlib.util.spec_from_file_location("compat_check", here / "check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

SCHEMA = build_schema("""
type Query { about: AppInfo  labels(search: String, first: Int): String }
type AppInfo { version: String }
input LabelAddInput { value: String! }
type Label { id: ID }
type Mutation { labelAdd(input: LabelAddInput!): Label }
""")


def op(query, **variables):
    return {"name": "t", "query": query, "variables": variables}


def never_run(query, variables):
    raise AssertionError("must not run")


def test_a_field_the_server_lacks_fails_without_running():
    problems = check.check(SCHEMA, op("{ about { version build } }"), never_run)
    assert problems and "build" in problems[0]


def test_a_renamed_argument_or_input_field_fails():
    assert check.check(SCHEMA, op('{ labels(query: "x") }'), never_run)
    m = "mutation($v: LabelAddInput!) { labelAdd(input: $v) { id } }"
    assert check.check(SCHEMA, op(m, v={"name": "x"}), never_run)


def test_a_valid_mutation_is_never_run():
    m = "mutation($v: String!) { labelAdd(input: {value: $v}) { id } }"
    assert check.check(SCHEMA, op(m, v="hex-keep"), never_run) == []


def test_a_query_runs_and_server_errors_fail():
    calls = []

    def run(query, variables):
        calls.append(query)
        return ["Unsupported filter key"]

    assert check.check(SCHEMA, op("{ about { version } }"), run) == ["Unsupported filter key"]
    assert calls == ["{ about { version } }"]


def test_manifest_resolves_our_real_queries():
    from hex_common import watchlist

    ops = check.operations(json.loads(check.MANIFEST.read_text()))
    (wl,) = [o for o in ops if o["name"] == "watchlist read"]
    assert wl["query"] is watchlist._QUERY and wl["variables"]["filters"] is watchlist._FILTERS


def test_manifest_resolves_connector_queries():
    from connector_telegram import chats
    from hex_common import countries

    ops = check.operations(json.loads(check.MANIFEST.read_text()))
    (tg,) = [o for o in ops if o["name"] == "telegram chat list"]
    assert tg["query"] is chats._QUERY and tg["variables"]["filters"] is chats._FILTERS
    (names,) = [o for o in ops if o["name"] == "telegram country names"]
    assert names["query"] is countries._QUERY
    from connector_nvd_kev import kev

    (k,) = [o for o in ops if o["name"] == "KEV CVEs without CVSS"]
    assert k["query"] is kev._QUERY and k["variables"]["filters"] is kev._FILTERS
    from connector_nvd_kev import exploits

    (ex,) = [o for o in ops if o["name"] == "CVEs in OpenCTI by exact name (exploit pass)"]
    assert (
        ex["query"] is exploits._EXISTING and ex["variables"]["filters"] is exploits._SAMPLE_FILTERS
    )
    from connector_nvd_kev import cisa

    (kc,) = [o for o in ops if o["name"] == "KEV CVEs in OpenCTI (for CISA notes)"]
    assert kc["query"] is cisa._KEV_CVES and kc["variables"]["filters"] is cisa._KEV_FILTERS
    (kn,) = [o for o in ops if o["name"] == "KEV CVEs that have a CISA note"]
    assert kn["query"] is cisa._NOTED and kn["variables"]["filters"] is cisa._NOTED_FILTERS
    from service_alerting import stream

    (st,) = [o for o in ops if o["name"] == "find the alerting live stream"]
    assert st["query"] is stream._FIND
    from service_alerting import lookback

    (lb,) = [o for o in ops if o["name"] == "stored objects naming a new alert term"]
    assert lb["query"] is lookback._QUERY and lb["variables"]["filters"] is lookback._FILTERS
    from service_alerting import health

    (hm,) = [o for o in ops if o["name"] == "stack monitor: connector state and queues"]
    assert hm["query"] is health._CONNECTORS
    from service_reporting import reports as report_pdfs

    (vr,) = [o for o in ops if o["name"] == "vulnerability report tiers"]
    assert vr["query"] is report_pdfs._VULNS
    (ar,) = [o for o in ops if o["name"] == "asset report: reports naming a term"]
    assert ar["query"] is report_pdfs._REPORTS
    from connector_report_links import reports

    (rl,) = [o for o in ops if o["name"] == "reports without links"]
    assert rl["query"] is reports._QUERY and rl["variables"]["filters"] is reports._FILTERS


def test_manifest_lists_every_deploy_script_call():
    scripts = ("retention.sh", "connector-user.sh", "lib.sh")
    used = {
        q
        for f in scripts
        for q in re.findall(r"gql '([^']+)'", (here.parent / "deploy" / f).read_text())
    }
    listed = {o.get("query") for o in json.loads(check.MANIFEST.read_text())["operations"]}
    assert used and used <= listed, used - listed


def test_fragments_are_allowed():
    q = "query { about { ...v } } fragment v on AppInfo { version }"
    assert check.check(SCHEMA, op(q), lambda q, v: []) == []


def test_only_our_module_references_resolve():
    assert check.resolve("hex_common.watchlist:WATCH_LABEL") == "hex-watch"
    assert check.resolve("connector_telegram.chats:CHAT_LABEL") == "hex-telegram"
    assert check.resolve("hex_x: a:b") == "hex_x: a:b"
    assert check.resolve("hex-keep") == "hex-keep"
