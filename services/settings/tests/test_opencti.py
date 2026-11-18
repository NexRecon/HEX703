from service_settings import opencti


class Api:
    """A fake OpenCTI: one watchlist term, labels by id, records every mutation."""

    def __init__(self, labels=None, fail=None):
        self.labels = dict(labels or {"hex-watch": "l-w", "alert:soc": "l-s"})
        self.term = {"id": "t-1", "entity_type": "Domain-Name",
                     "representative": {"main": "example.com"},
                     "objectLabel": [{"id": "l-w", "value": "hex-watch"},
                                     {"id": "l-s", "value": "alert:soc"},
                                     {"id": "l-x", "value": "team-x"}]}  # fmt: skip
        self.calls, self.fail = [], fail
        self.stix_cyber_observable = self.identity = self.tool = self

    def query(self, q, v):
        self.calls.append((q.split()[1].split("(")[0], v))
        if self.fail and self.fail in q:
            return {"errors": [{"message": "You are not allowed to do this."}]}
        if "SettingsTerms" in q:
            return {"data": {"stixCoreObjects": {"edges": [{"node": self.term}],
                                                 "pageInfo": {"hasNextPage": False}}}}  # fmt: skip
        if "SettingsLabelAdd" in q:
            self.labels[v["v"]] = f"l-{v['v']}"
            return {"data": {"labelAdd": {"id": self.labels[v["v"]], "value": v["v"]}}}
        if "SettingsLabel" in q:
            want = v["filters"]["filters"][0]["values"][0]
            edges = [{"node": {"id": i, "value": n}} for n, i in self.labels.items() if n == want]
            return {"data": {"labels": {"edges": edges}}}
        return {"data": {"stixCoreObjectEdit": {"x": {"id": "ok"}}, "me": {"name": "analyst"}}}

    def create(self, **kw):
        self.calls.append(("create", kw))
        return {"id": "new-1"}


def test_terms_with_label_ids():
    (t,) = opencti.terms(Api())
    assert t == {"id": "t-1", "kind": "domain", "value": "example.com",
                 "labels": {"hex-watch": "l-w", "alert:soc": "l-s", "team-x": "l-x"}}  # fmt: skip


def test_relabel_creates_missing_labels_and_removes_by_id():
    api = Api()
    opencti.relabel(api, "t-1", {"severity:high"}, {"alert:soc": "l-s"})
    names = [c[0] for c in api.calls]
    assert "SettingsLabelAdd" in names
    assert ("SettingsRefAdd", {"id": "t-1", "to": "l-severity:high"}) in api.calls
    assert ("SettingsRefDelete", {"id": "t-1", "to": "l-s"}) in api.calls


def test_add_term_creates_the_right_object_with_hex_watch():
    api = Api()
    assert opencti.add_term(api, "Organization", "Acme Corp") == "new-1"
    kind, kw = next(c for c in api.calls if c[0] == "create")
    assert kw == {"type": "Organization", "name": "Acme Corp", "objectLabel": ["l-w"]}
    assert ("SettingsRefAdd", {"id": "new-1", "to": "l-w"}) in api.calls  # existing object too


def test_unwatch_removes_hex_watch_and_rules_only():
    api = Api()
    opencti.unwatch(api, "t-1", {"hex-watch": "l-w", "alert:soc": "l-s", "team-x": "l-x"})
    removed = sorted(v["to"] for n, v in api.calls if n == "SettingsRefDelete")
    assert removed == ["l-s", "l-w"]  # team-x stays, the object is not deleted


def test_a_refusal_is_shown_as_opencti_said_it():
    import pytest

    with pytest.raises(opencti.OpenCTIError, match="not allowed"):
        opencti.relabel(Api(fail="labelAdd"), "t-1", {"severity:high"}, {})


def test_a_pycti_exception_becomes_opencti_s_message():
    import pytest

    class Raising(Api):
        def query(self, q, v):
            raise ValueError(
                {"name": "FORBIDDEN_ACCESS", "error_message": "You are not allowed to do this."}
            )

    with pytest.raises(opencti.OpenCTIError, match="^You are not allowed to do this.$"):
        opencti.terms(Raising())
