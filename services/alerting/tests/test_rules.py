from hex_common.watchlist import Term
from service_alerting import rules

EXT = "extension-definition--ea279b3e-5c71-4632-ac08-831c66a786ba"


def obj(stix_type="report", score=None, labels=None, **fields):
    ext = {"id": "internal-1", "type": "Report", "score": score, "labels": labels}
    return {"id": f"{stix_type}--1", "type": stix_type, "extensions": {EXT: ext}, **fields}


DOMAIN = Term("domain", "example.com", alerts=frozenset({"soc"}))
ORG = Term("organization", "Acme Corp", alerts=frozenset({"owner", "soc"}))
SILENT = Term("keyword", "acme", alerts=frozenset())  # watched, no alert label


def test_domain_term_matches_subdomain_in_report_text():
    (a,) = rules.alerts(obj(name="Leak", description="dump of vpn.example.com users"), [DOMAIN])
    assert a.term == "domain 'example.com'" and a.channels == ("soc",)
    assert a.object_id == "internal-1" and a.key == "domain:example.com|report--1"


def test_observable_value_and_organization_name_match():
    assert rules.alerts(obj("domain-name", value="mail.example.com"), [DOMAIN])
    (a,) = rules.alerts(obj("identity", name="Acme Corp"), [ORG])
    assert a.channels == ("owner", "soc")


def test_arabic_keyword_with_joined_particle():
    syria = Term("keyword", "\u0633\u0648\u0631\u064a\u0627", alerts=frozenset({"owner"}))
    assert rules.alerts(
        obj(name="\u0647\u062c\u0648\u0645 \u0628\u0633\u0648\u0631\u064a\u0627"), [syria]
    )  # noqa: E501


def test_term_without_alert_label_raises_nothing():
    assert rules.alerts(obj(name="acme leaked"), [SILENT]) == []


def test_min_score_threshold():
    strict = Term("domain", "example.com", alerts=frozenset({"soc"}), min_score=70)
    assert rules.alerts(obj(score=80, value="example.com"), [strict])
    assert rules.alerts(obj(score=60, value="example.com"), [strict]) == []
    assert rules.alerts(obj(value="example.com"), [strict]) == []  # no score: below any threshold
    assert rules.alerts(obj(confidence=90, value="example.com"), [strict])  # confidence as score


def test_watchlist_objects_themselves_raise_nothing():
    assert (
        rules.alerts(obj("domain-name", value="example.com", labels=["hex-watch"]), [DOMAIN]) == []
    )  # noqa: E501
    assert (
        rules.alerts(obj("domain-name", value="example.com", **{"labels": ["HEX-WATCH"]}), [DOMAIN])
        == []
    )  # noqa: E501


def test_object_without_text_raises_nothing():
    assert rules.alerts(obj("relationship"), [DOMAIN]) == []


def test_watchlist_observable_with_labels_in_its_second_extension_raises_nothing():
    # the shape of a Domain-Name create event on the live stream (7.261109.0)
    term_obj = {
        "id": "domain-name--1",
        "type": "domain-name",
        "value": "example.com",
        "extensions": {
            EXT: {"id": "internal-9", "type": "Domain-Name", "labels_ids": ["l1", "l2"]},
            "extension-definition--sco": {"labels": ["hex-watch", "alert:soc"], "score": 50},
        },
    }
    assert rules.alerts(term_obj, [DOMAIN]) == []
    term_obj["extensions"]["extension-definition--sco"]["labels"] = []
    (a,) = rules.alerts(term_obj, [DOMAIN])  # same observable, not on the watchlist
    assert a.object_id == "internal-9" and a.score == 50


def test_the_alert_notes_this_service_writes_raise_nothing():
    """No loop: an alert note names the term, but must never raise the next alert."""
    import json

    from service_alerting import lookback, record

    n = record.note("C-1", "critical", "domain 'example.com' matched Report X",
                    "Watchlist term domain 'example.com' matched ...", [])  # fmt: skip
    assert rules.alerts(json.loads(n.serialize()), [DOMAIN]) == []  # as a stream event
    hit = {"id": "x", "standard_id": n.id, "entity_type": "Note",
           "representative": {"main": n.abstract, "secondary": n.content},
           "objectLabel": [{"value": "hex-alert"}, {"value": "sev:critical"}]}  # fmt: skip
    assert rules.alerts(lookback.as_object(hit), [DOMAIN]) == []  # as a look-back search hit
    hit["objectLabel"] = []
    assert rules.alerts(lookback.as_object(hit), [DOMAIN])  # the same text without it: a match


def test_notes_by_this_service_raise_nothing_even_without_their_label():
    o = obj("note", content="example.com was seen", created_by_ref=rules.AUTHOR_ID)
    assert rules.alerts(o, [DOMAIN]) == []


def test_the_alert_carries_the_terms_markings_too():
    red = "marking-definition--5e57c739-391a-4eb3-b6be-7d15ca92d5ed"
    amber = "marking-definition--f88d31f6-486f-44da-b317-01333bde0b82"
    term = DOMAIN.__class__(**{**DOMAIN.__dict__, "markings": (red,)})
    (a,) = rules.alerts(obj("report", name="example.com leak", object_marking_refs=[amber]), [term])
    assert set(a.markings) == {red, amber}  # the note names the term: a TLP:RED term stays red


def test_ransomware_live_author_id_is_the_one_on_dev():
    assert rules.RANSOMWARE_LIVE == "identity--098b49c5-5c08-53e9-87ad-d237f39c94ed"  # seen on dev


def test_a_ransomware_victim_post_is_critical_whatever_the_terms_severity():
    acme = Term("organization", "Acme Corp", alerts=frozenset({"soc"}), severity="medium")
    rl = rules.RANSOMWARE_LIVE
    post = obj("report", name="lockbit has published a new victim: Acme Corp",
               report_types=["Ransomware-report"], created_by_ref=rl)  # fmt: skip
    (a,) = rules.alerts(post, [acme])
    assert a.victim and a.severity == "critical"
    (b,) = rules.alerts(obj("report", name="Acme Corp quarterly news"), [acme])
    assert not b.victim and b.severity == "medium"
    other = obj("report", name="Our analysis: Acme Corp", report_types=["Ransomware-report"])
    (c,) = rules.alerts(other, [acme])  # the same type by another author: not a victim post
    assert not c.victim and c.severity == "medium"


def test_the_victims_organization_alerts_only_on_what_its_report_may_lack():
    acme = Term("organization", "Acme Corp", alerts=frozenset({"soc"}))
    org = obj("identity", name="Acme Corp", identity_class="organization",
              created_by_ref=rules.RANSOMWARE_LIVE)  # fmt: skip
    assert rules.alerts(org, [acme]) == []  # its name is in the victim report's title: once
    site = Term("domain", "acme.example", alerts=frozenset({"soc"}))
    org2 = obj("identity", name="Acme Corp", description="site: www.acme.example",
               identity_class="organization", created_by_ref=rules.RANSOMWARE_LIVE)  # fmt: skip
    (a,) = rules.alerts(org2, [site])  # matched elsewhere than the name: still alerts
    assert a.victim and a.severity == "critical"
    other = obj("identity", name="Acme Corp", identity_class="organization")
    assert rules.alerts(other, [acme])  # the same organization from another source still does


def test_the_victims_domain_from_ransomware_live_is_critical_too():
    site = Term("domain", "acme.example", alerts=frozenset({"soc"}), severity="medium")
    dom = obj("domain-name", value="acme.example", created_by_ref=rules.RANSOMWARE_LIVE)
    (a,) = rules.alerts(dom, [site])
    assert a.victim and a.severity == "critical"


def test_look_back_sees_the_report_type():
    from service_alerting import lookback

    hit = {"id": "x", "standard_id": "report--1", "entity_type": "Report",
           "representative": {"main": "lockbit has published a new victim: Acme Corp"},
           "report_types": ["Ransomware-report"], "objectLabel": [],
           "createdBy": {"standard_id": rules.RANSOMWARE_LIVE}}  # fmt: skip
    acme = Term("organization", "Acme Corp", alerts=frozenset({"soc"}))
    (a,) = rules.alerts(lookback.as_object(hit), [acme])
    assert a.victim and a.severity == "critical"
