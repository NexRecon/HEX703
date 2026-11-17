import json

from connector_nvd_kev import __main__ as app
from connector_nvd_kev import cisa


def entry(cve, notes="https://vendor.example/advisory"):
    return {"cveID": cve, "dateAdded": "2026-11-17", "dueDate": "2026-12-01",
            "requiredAction": "Apply mitigations per vendor instructions.",
            "knownRansomwareCampaignUse": "Known", "notes": notes}  # fmt: skip


class Api:
    """KEV CVEs in OpenCTI, and the CVEs that already have a KEV note; two pages each."""

    def __init__(self, kev, noted, by=None):
        self.kev, self.noted, self.calls, self.by = kev, noted, [], by or {}

    def query(self, q, v):
        self.calls.append((q, v))
        first = v["after"] is None
        if "KevCves" in q:
            names = self.kev[:1] if first else self.kev[1:]
            edges = [{"node": {"name": n}} for n in names]
            key = "vulnerabilities"
        else:
            names = self.noted[:1] if first else self.noted[1:]
            edges = [{"node": {"createdBy": {"standard_id": self.by.get(n, cisa.AUTHOR.id)},
                               "objects": {"edges": [{"node": {"name": n}}, {"node": {}}]}}}
                     for n in names]  # fmt: skip
            key = "notes"
        info = {"hasNextPage": first, "endCursor": "c1"}
        return {"data": {key: {"edges": edges, "pageInfo": info}}}


def test_notes_only_kev_cves_in_opencti_without_a_note():
    api = Api(kev=["CVE-1", "CVE-2", "CVE-3"], noted=["CVE-2", "CVE-9"])
    entries = [
        entry("CVE-1"),
        entry("CVE-2"),
        entry("CVE-3"),
        entry("CVE-4"),
    ]  # CVE-4 not in OpenCTI
    assert [e["cveID"] for e in cisa.to_note(api, entries)] == ["CVE-1", "CVE-3"]
    filters = [v["filters"]["filters"][0] for _, v in api.calls]
    assert {"key": ["x_opencti_cisa_kev"], "values": ["true"]} in filters
    assert {"key": ["attribute_abstract"], "values": [cisa.ABSTRACT]} in filters
    assert [v["after"] for _, v in api.calls] == [None, "c1", None, "c1"]  # every page read


def test_a_look_alike_note_by_someone_else_does_not_count_and_odd_entries_are_skipped():
    api = Api(kev=["CVE-1", "CVE-2", "CVE-3"], noted=["CVE-1", "CVE-2"], by={"CVE-2": "x"})
    odd = entry("CVE-3") | {"dueDate": None}
    assert [e["cveID"] for e in cisa.to_note(api, [entry("CVE-1"), entry("CVE-2"), odd])] == [
        "CVE-2"
    ]


def test_note_holds_cisa_fields_on_the_cve_by_cisa():
    n = cisa.note(entry("CVE-2026-1"))
    assert n.abstract == cisa.ABSTRACT and n.created_by_ref == cisa.AUTHOR.id
    assert n.object_refs == [app.pycti.Vulnerability.generate_id("CVE-2026-1")]
    for text in ("**Required action:** Apply mitigations per vendor instructions.",
                 "**Due date:** 2026-12-01", "**Known ransomware campaign use:** Known",
                 "**CISA notes:** https://vendor.example/advisory"):  # fmt: skip
        assert text in n.content
    assert n.id == cisa.note(entry("CVE-2026-1")).id  # same entry, same note: re-sends upsert
    assert "CISA notes" not in cisa.note(entry("CVE-2026-1", notes="")).content
    # CISA gives some CVEs word-for-word the same entry (seen: CVE-2026-88771/88772)
    assert cisa.note(entry("CVE-2026-1")).id != cisa.note(entry("CVE-2026-2")).id


def test_author_is_the_official_kev_connectors_cisa_identity():
    assert cisa.AUTHOR.id == "identity--80f07246-1c8c-5225-9ac5-fba6d6345f99"  # seen on dev


def test_kev_notes_pass_batches(monkeypatch):
    monkeypatch.setattr(app, "BATCH", 2)
    api = Api(kev=["CVE-1", "CVE-2", "CVE-3"], noted=[])
    sent = []
    assert app.kev_notes(api, [entry(c) for c in ("CVE-1", "CVE-2", "CVE-3")], sent.append) == 3
    sizes = [len([o for o in json.loads(b)["objects"] if o["type"] == "note"]) for b in sent]
    assert sizes == [2, 1]
