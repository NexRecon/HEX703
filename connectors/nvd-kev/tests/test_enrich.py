import json

from connector_nvd_kev import __main__ as app
from connector_nvd_kev import kev, nvd


class Api:
    def __init__(self, names):
        self.names, self.calls = names, []

    def query(self, q, v):
        self.calls.append(v)
        edges = [{"node": {"name": n}} for n in self.names]
        return {"data": {"vulnerabilities": {"edges": edges, "pageInfo": {"hasNextPage": False}}}}


class Nvd:
    def cve(self, cve_id):
        if cve_id == "CVE-2020-0404":
            return None
        if cve_id == "CVE-2020-0500":
            raise nvd.NvdError("CVE-2020-0500: NVD did not answer (503)")
        return {"id": cve_id, "published": "2020-01-01T00:00:00.000",
                "lastModified": "2020-01-02T00:00:00.000",
                "metrics": {"cvssMetricV31": [{"type": "Primary", "cvssData": {"baseScore": 9.8}}]}}  # fmt: skip  # noqa: E501


def test_asks_opencti_only_for_kev_cves_without_any_score():
    api = Api([])
    kev.missing(api)
    keys = {f["key"][0]: f.get("operator", "eq") for f in api.calls[0]["filters"]["filters"]}
    assert keys == {"x_opencti_cisa_kev": "eq", "x_opencti_cvss_base_score": "nil",
                    "x_opencti_cvss_v2_base_score": "nil"}  # fmt: skip


def test_one_pass_counts_and_batches(monkeypatch):
    monkeypatch.setattr(app, "BATCH", 2)
    names = ["CVE-2020-0001", "CVE-2020-0002", "CVE-2020-0003", "CVE-2020-0404", "CVE-2020-0500"]
    sent = []
    counts = app.enrich(Api(names + ["GHSA-not-a-cve"]), Nvd(), sent.append)
    assert counts == {"looked up": 5, "enriched": 3, "not in NVD": 1, "failed": 1}
    batches = [
        [o["name"] for o in json.loads(b)["objects"] if o["type"] == "vulnerability"] for b in sent
    ]
    assert batches == [["CVE-2020-0001", "CVE-2020-0002"], ["CVE-2020-0003"]]


def test_pass_stops_after_failures_in_a_row():
    class Down:
        calls = 0

        def cve(self, cve_id):
            Down.calls += 1
            raise nvd.NvdError(f"{cve_id}: NVD did not answer (403)")

    names = [f"CVE-2020-{n:04d}" for n in range(1, 20)]
    counts = app.enrich(Api(names), Down(), [].append)
    assert Down.calls == app.GIVE_UP and counts["failed"] == app.GIVE_UP
