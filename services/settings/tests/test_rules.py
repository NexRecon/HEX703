import pytest

from service_settings import rules

CH = ["owner", "soc"]


def test_wanted_labels_from_the_form():
    form = {"alert": ["soc", "nope"], "severity": ["critical"], "min_score": ["70"]}
    assert rules.wanted(form, CH) == {"alert:soc", "severity:critical", "min-score:70"}
    assert rules.wanted({"severity": ["medium"]}, CH) == set()  # medium is the default


@pytest.mark.parametrize("form", [{"severity": ["urgent"]}, {"min_score": ["101"]},
                                  {"min_score": ["-1"]}, {"min_score": ["²"]}])  # fmt: skip
def test_bad_values_are_refused(form):
    with pytest.raises(rules.FormError):
        rules.wanted(form, CH)


def test_changes_touch_only_rule_labels():
    current = ["hex-watch", "Alert:Owner", "severity:high", "tlp-team", "min-score:40"]
    add, remove = rules.changes(current, {"alert:owner", "alert:soc", "min-score:40"})
    assert add == {"alert:soc"} and remove == {"severity:high"}  # case-insensitive, others kept


def test_new_term_kind_and_value():
    assert rules.new_term({"kind": ["domain"], "value": [" example.com "]}) == (
        "Domain-Name", "example.com")  # fmt: skip
    bad = [
        {"kind": ["virus"], "value": ["x"]},
        {"kind": ["domain"], "value": [""]},
        {"kind": ["keyword"], "value": ["a\nb"]},
        {"kind": ["keyword"], "value": ["x" * 201]},
    ]
    for form in bad:
        with pytest.raises(rules.FormError):
            rules.new_term(form)


def test_a_save_never_drops_an_alert_label_for_a_channel_the_page_does_not_know():
    labels = ["hex-watch", "alert:soc", "alert:gone", "severity:high"]
    add, remove = rules.changes(labels, {"alert:soc"}, ["soc"])  # gone: not in the channels file
    assert add == set() and remove == {"severity:high"}
    add, remove = rules.changes(labels, set(), [])  # the channels file is missing
    assert remove == {"severity:high"}
    assert rules.changes(labels, set())[1] == {"alert:soc", "alert:gone", "severity:high"}
