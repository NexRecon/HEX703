import json
from html.parser import HTMLParser

import pycti
import pytest
import stix2

from connector_leakradar import stix
from hex_common import textmatch
from hex_common.watchlist import Term

RAW_RUN = {
    "id": 7,
    "sent_at": "2026-11-05T23:27:05.539600Z",
    "notification_type": "raw",
    "dataset": "raw_files",
    "notification_value": None,
    "notification_filters": {"q": "corp.example"},
    "notification_label": "corp raw",
    "new_leaks_count": 2,
    "unlocked_count": 0,
    "points_spent": 0,
}
RAW_ITEM = {
    "id": "a1",
    "item_type": "raw",
    "container_id": 12,
    "entry_path": "logs/host1/passwords.txt",
    "seq": 3,
    "ingested_at": "2026-11-05T20:00:00Z",
}
LEAK_ITEM = {
    "username": "jdoe@corp.example",
    "username_masked": "j***@corp.example",
    "password": "Summer2026!",
    "url": "https://vpn.corp.example/login",
    "added_at": "2026-11-01T00:00:00Z",
    "password_strength": 3,
}


def objects(run, items):
    return json.loads(stix.bundle(stix.report(run, items)))["objects"]


def test_raw_monitor_term_comes_from_its_filters():
    assert stix.monitored(RAW_RUN) == "corp.example"
    assert stix.monitored({**RAW_RUN, "notification_value": "mail@corp.example"}) == (
        "mail@corp.example"
    )
    assert stix.monitored({"notification_filters": None}) == ""


def test_monitored_term_becomes_the_right_observable():
    assert isinstance(stix.observable("Corp.Example"), stix2.DomainName)
    assert stix.observable("Corp.Example").value == "corp.example"
    assert isinstance(stix.observable("ceo@corp.example"), stix2.EmailAddress)
    assert stix.observable("CEO@corp.example") == stix.observable("ceo@corp.example")
    assert stix.observable("project falcon").type == "text"


def test_one_report_per_run_containing_the_term_and_listing_where_it_was_found():
    obs, report = stix.report(RAW_RUN, [RAW_ITEM])
    assert report.object_refs == [obs.id] and report.labels == ["leakradar"]
    assert report.name == "LeakRadar alert 7: corp.example"
    assert "logs/host1/passwords.txt" in report.description and "seq: 3" in report.description
    assert report.object_marking_refs == [stix2.TLP_AMBER.id]


def test_same_run_gives_the_same_ids_so_a_rerun_creates_nothing_new():
    first = {o["id"] for o in objects(RAW_RUN, [RAW_ITEM])}
    again = {o["id"] for o in objects(RAW_RUN, [RAW_ITEM, RAW_ITEM])}
    assert first == again
    _, report = stix.report(RAW_RUN, [])
    assert report.id == pycti.Report.generate_id(report.name, RAW_RUN["sent_at"])


def test_password_and_full_username_never_reach_the_bundle():
    run = {**RAW_RUN, "dataset": "stealer_logs", "notification_value": "corp.example"}
    text = stix.bundle(stix.report(run, [LEAK_ITEM]))
    assert "Summer2026" not in text and "jdoe@" not in text
    assert "j***@corp.example" in text and "vpn.corp.example/login" in text


def test_item_kind_without_item_type():
    assert stix.kind(LEAK_ITEM) == "leak"
    assert stix.kind({"title": "x", "content": "secret post"}) == "dark_web"


def test_long_runs_are_cut_and_counted():
    _, report = stix.report(RAW_RUN, [RAW_ITEM] * (stix.MAX_LINES + 5))
    assert report.description.count("entry_path:") == stix.MAX_LINES
    assert "and 5 more" in report.description


def test_monitor_without_term_falls_back_to_its_label():
    _, report = stix.report({**RAW_RUN, "notification_filters": {}}, [])
    assert report.name == "LeakRadar alert 7: corp raw"


def test_credentials_in_a_leaked_url_are_dropped():
    item = {**LEAK_ITEM, "url": "https://jdoe:Hunter2@vpn.corp.example:8443/login?user=jdoe#t"}
    text = stix.line(item)
    assert "Hunter2" not in text and "jdoe" not in text.replace("j***", "")
    assert "url: https://vpn.corp.example/login" in text


DARK_RUN = {**RAW_RUN, "notification_type": "dark_web", "dataset": "dark_web",
            "notification_filters": {"query": "corp"}, "notification_label": "corp"}  # fmt: skip
POST = {
    "id": "p1",
    "title": "Selling corp.example VPN access",
    "author": "seller01",
    "target": "corp.example",
    "source_name": "Forum A",
    "published_at": "2026-11-20",
    "source_ref": "http://forum.example/t/1?sid=abc",
    "content": "Fresh access. jdoe@corp.example:Summer2026! works. password = Hunter2 "
    + "more text " * 60,
}


def test_dark_web_post_is_a_block_one_field_per_line_as_found():
    report = stix.report(DARK_RUN, [POST], "http://r/post")[-1]
    text = report.description
    assert report.name == "LeakRadar alert 7: corp"
    block = text[text.index("- **Selling corp.example VPN access**") :].splitlines()
    assert block[1:6] == [
        "  - author: seller01",
        "  - target: corp.example",
        "  - forum: Forum A",
        "  - published: 2026-11-20",
        "  - link: http://forum.example/t/1",
    ]
    snippet = block[6].removeprefix("  - text: ")
    assert snippet.startswith("Fresh access.") and len(snippet.replace("\\", "")) == stix.SNIPPET
    assert snippet.endswith("…") and block[7] == "  - [full post](http://r/post?id=p1)"
    assert "sid=" not in text  # URLs stay bare; the post's words are stored as found (#203)
    assert "jdoe@corp.example:Summer2026" in text and "Hunter2" in text
    assert stix.line({"title": "", "content": "x"}).startswith("- **untitled post**")
    assert "\n" not in stix.line(RAW_ITEM)  # raw-file and credential results stay on one line
    tricky = stix.line({"title": "a\n- b", "content": "line one\n- fake item\n\nline two"})
    assert tricky.splitlines() == ["- **a - b**", "  - text: line one - fake item line two"]


REVEAL = "http://127.0.0.1:8090/leakradar/post"


def test_a_dark_web_line_links_to_the_full_post_page():
    report = stix.report(DARK_RUN, [POST, {**POST, "id": "a/b?c"}], REVEAL)[-1]
    assert f"[full post]({REVEAL}?id=p1)" in report.description
    assert f"({REVEAL}?id=a%2Fb%3Fc)" in report.description
    assert "full post" not in stix.line(POST)  # no page set: no link
    assert "full post" not in stix.line({k: v for k, v in POST.items() if k != "id"}, REVEAL)
    assert "full post" not in stix.line(LEAK_ITEM, REVEAL)


def test_dark_web_findings_carry_the_dark_web_label():
    assert stix.report(DARK_RUN, [])[-1].labels == ["leakradar", "dark-web"]
    assert stix.report(RAW_RUN, [POST])[-1].labels == ["leakradar", "dark-web"]  # by its items
    assert stix.report(RAW_RUN, [RAW_ITEM, LEAK_ITEM])[-1].labels == ["leakradar"]
    assert stix.post_report(POST, [stix.observable("corp").id]).labels == ["leakradar", "dark-web"]


def test_each_post_is_its_own_report_with_an_id_from_the_post_only():
    a = stix.observable("corp").id
    b = stix.observable("syria").id
    first = stix.post_report(POST, [a], REVEAL)
    again = stix.post_report({**POST, "title": "edited title"}, [b])  # another word, a new title
    assert first.id == again.id  # saved again: the same Report, never a duplicate
    assert first.id != stix.post_report({**POST, "id": "p2"}, [a]).id
    assert first.object_refs == [a] and first.name == "Dark web: Selling corp.example VPN access"
    text = first.description
    assert "**author:** seller01" in text and "**link:** http://forum.example/t/1" in text
    assert POST["content"] in text  # the whole post, as found (#203)
    refs = {r["source_name"]: r for r in first.external_references}
    assert refs["Forum A"]["external_id"] == "p1" and "sid=" not in refs["Forum A"]["url"]
    assert refs["HEX703 full post (admins)"]["url"] == f"{REVEAL}?id=p1"
    assert first.published.year == 2026


def test_posts_with_the_same_title_and_date_are_two_reports_for_opencti():
    """OpenCTI computes its own id from name and published, whatever STIX id it is given."""

    def platform_id(report):
        obj = json.loads(report.serialize())
        return pycti.Report.generate_id(obj["name"], obj["published"])

    a = stix.observable("corp").id
    first = stix.post_report(POST, [a])
    other = stix.post_report({**POST, "id": "p2"}, [a])
    assert first.name == other.name and platform_id(first) != platform_id(other)
    assert platform_id(first) == platform_id(stix.post_report(POST, [a]))
    for r in (first, other):  # still the post's own second
        assert r.published.isoformat().startswith("2026-11-20T00:00:00")
        assert r.published.microsecond % 1000 == 0  # OpenCTI keeps milliseconds only


@pytest.mark.parametrize("field", ["title", "author", "target", "source_name", "content"])
@pytest.mark.parametrize("address", ["jdoe@corp.example", "jane_doe@corp.example",
                                     "j__d_@corp.example"])  # fmt: skip
def test_an_email_watchlist_word_matches_the_stored_post(field, address):
    """Alerting and reporting match a Report's name and description (hex_common.textmatch)."""
    post = {**POST, "content": "", field: f"combo {address}:Summer2026! for sale"}
    report = stix.post_report(post, [stix.observable("corp").id])
    words = [Term("email", address.upper()), Term("email", "x" + address)]
    assert textmatch.hits(f"{report.name}\n{report.description}", words) == words[:1]
    assert address not in report.name  # names reach alerts and logs: still masked (D13)


def test_an_underscore_that_could_start_emphasis_is_escaped():
    assert stix.md_safe("a_b __c__ _d_ (_e_) f_*g*") == (
        r"a_b \_\_c__ \_d_ (\_e_) f_\*g\*")  # fmt: skip


def test_a_dark_web_alert_contains_its_posts_each_kept_once():
    objs = stix.report(DARK_RUN, [POST, {**POST, "id": "p2"}, RAW_ITEM], REVEAL)
    posts = [o for o in objs if o.type == "report" and o.name.startswith("Dark web: ")]
    run = objs[-1]
    assert len(posts) == 2 and set(run.object_refs) >= {p.id for p in posts}


def test_forum_text_cannot_render_images_links_or_html_in_opencti():
    body = "hi ![](http://t.example/b.png) <img src=y> ``` [link](http://z)"
    evil = {
        **POST,
        "author": "![x](http://t.example/a.png)",
        "title": "<img src=x>",
        "content": body,
    }
    report = stix.post_report(evil, [stix.observable("corp").id])
    head, body = report.description.split("```text\n", 1)
    assert "](http" not in head.replace("\\]", "")  # the author field is escaped
    assert body.endswith("\n```") and body.count("```") == 1  # one plain-text block, not broken
    import re

    assert not re.search(r"(?<!\\)[<!\[]", stix.line(evil).removeprefix("- **"))  # all escaped


def test_leaked_logins_report_has_accounts_unlocked_passwords_and_a_stable_id():
    leaks = [{"username": "JDoe@corp.example", "password": "Summer2026!", "unlocked": True,
              "url": "https://vpn.corp.example/login?u=1", "password_strength": 3},
             {"username": "svc_backup", "password": "x", "unlocked": True},
             {"username_masked": "a***@corp.example", "unlocked": False,
              "password": "LockedPw"}]  # fmt: skip
    objs = stix.logins_report("corp.example", "employees", leaks)
    text = stix.bundle(objs)
    report = objs[-1]
    assert "password: `Summer2026!`" in report.description and "u=1" not in text
    assert "LockedPw" not in text and "password: not unlocked" in report.description
    assert not any("Summer2026" in o.serialize() for o in objs[:-1])  # in the Report only
    assert report.object_marking_refs == stix.AMBER
    kinds = sorted(o.type for o in objs if o.type in ("email-addr", "user-account"))
    assert kinds == ["email-addr", "user-account"]  # the locked one has no account
    assert "jdoe@corp.example" in text
    assert "a\\*\\*\\*@corp.example" in report.description
    again = stix.logins_report("corp.example", "employees", leaks[:1])[-1]
    assert again.id == report.id and report.labels == ["leakradar", "leaked-login"]


def test_a_password_is_shown_exactly_in_opencti_markdown():
    assert stix.md_exact("Summer2026!") == "`Summer2026!`"
    assert stix.md_exact("a&amp;~|==b==<i>") == "`a&amp;~|==b==<i>`"  # code: nothing renders
    assert stix.md_exact("a`b``c") == "``` a`b``c ```"  # a longer fence, never broken out of
    note = " (special characters shown as codes)"
    assert stix.md_exact("a  b\\n") == r"`a\u{20}\u{20}b\u{5c}n`" + note
    assert stix.md_exact("a\nb\u202ec\x00") == r"`a\u{a}b\u{202e}c\u{0}`" + note
    assert "\n" not in stix.md_exact("a\n- fake x\x85")  # never breaks out of its row


def test_a_password_in_a_title_is_in_the_text_but_not_in_the_name():
    post = {**POST, "title": "corp.example VPN password: Hunter2!"}
    report = stix.post_report(post, [stix.observable("corp").id])
    assert "Hunter2" not in report.name  # names reach alerts, notes and logs
    assert "**title:** corp.example VPN password: Hunter2\\!" in report.description


def test_bare_url_drops_credentials_without_a_scheme_and_is_never_markup():
    assert stix.bare_url("admin:Pw1@vpn.corp.example/login?u=1") == "vpn.corp.example/login"
    assert stix.bare_url("//admin:Pw1@vpn.corp.example/x") == "vpn.corp.example/x"
    assert stix.bare_url("admin:p?w#1@vpn.corp.example/x") == "vpn.corp.example/x"
    assert stix.bare_url("host.example:8080/Thread-ABC") == "host.example:8080/Thread-ABC"
    assert stix.bare_url("u:p@h.example/r?to=http://x") == "h.example/r"
    assert stix.bare_url("https://u:p@h.example/a_b?c#d") == "https://h.example/a_b"
    evil = stix.bare_url("http://h.example/![x](http://e.example/a.png)")
    assert "![" not in evil and "](" not in evil


def test_login_rows_stay_on_one_line():
    leak = {"username": "a b\n- fake", "unlocked": True, "password": "", "added_at": "x\n- y"}
    text = stix.logins_report("corp.example", "", [leak])[-1].description
    assert "\n- fake" not in text and "\n- y" not in text and "password: none given" in text


@pytest.mark.parametrize("bad", ["[Telegram] chan", "http://[x/", "foo\u2100bar", "http://\u2100/x",
                                 "https://[email protected]/login", "", "http://"])  # fmt: skip
def test_text_that_is_not_a_url_never_stops_a_run(bad):
    assert "[" not in stix.bare_url(bad)
    assert stix.post_report({**POST, "source_ref": bad}, [stix.observable("corp").id])
    assert stix.line({**POST, "source_ref": bad})


@pytest.mark.parametrize(
    ("url", "bare"),
    [
        ("vpn.corp.example/login?email=jdoe@corp.example&password=Pw1", "vpn.corp.example/login"),
        ("vpn.corp.example/cb#user=j@c.example&token=Pw1", "vpn.corp.example/cb"),
        ("//h.example/x?m=a@b.example&pw=Pw1", "//h.example/x"),
        ("medium.example/@user/post", "medium.example/@user/post"),
    ],
)
def test_an_address_in_a_query_never_brings_the_query_back(url, bare):
    assert stix.bare_url(url) == bare


def test_a_malformed_url_with_credentials_keeps_neither():
    assert "Pw1" not in stix.bare_url("http://[x/y?m=a@b.example&pw=Pw1")
    assert "Pw1" not in stix.bare_url("http://admin:Pw1@[x/y?t=Pw1")


class Page(HTMLParser):
    """What OpenCTI's PDF export would print from a Report's content, and the tags it uses."""

    def __init__(self, report):
        super().__init__()
        self.text, self.tags = "", set()
        content = json.loads(report.serialize())["x_opencti_content"]
        assert "\n" not in content  # a line break is <br/>: HTML joins the lines of a plain one
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        assert not attrs
        if tag == "br":
            self.text += "\n"

    def handle_data(self, data):
        self.text += data


EVIL = "<img src=x onerror=a()>**b** [l](http://x) <code>c</code> &lt;i&gt; <!-- d -->\r\nline 2"


def test_a_post_report_has_the_whole_post_as_content_for_the_pdf_export():
    post = {**POST, "title": "T <b>x</b>", "author": "<script>", "content": EVIL}
    page = Page(stix.post_report(post, [stix.observable("corp").id]))
    assert page.tags == {"p", "strong", "br"}  # nothing of the post renders
    assert page.text.endswith(EVIL.replace("\r\n", "\n"))  # and nothing of it is lost
    assert "title: T <b>x</b>\nauthor: <script>" in page.text
    assert "\\" not in page.text  # no markdown escapes


def test_a_post_with_no_text_still_has_content():
    page = Page(stix.post_report({"id": "p9"}, [stix.observable("corp").id]))
    assert page.text == "title: untitled post"


def test_an_alert_report_has_content_with_every_listed_result():
    dark = {**POST, "item_type": "dark_web", "title": "T <b>x</b>", "content": EVIL}
    items = [RAW_ITEM, {**LEAK_ITEM, "url": "https://u:pw@h.example/<b>?t=1"}, dark]
    page = Page(stix.report({**RAW_RUN, "notification_label": "<u>"}, items, REVEAL)[-1])
    assert page.tags == {"p", "ul", "li", "strong", "br"}
    assert "LeakRadar alert for 'corp.example'" in page.text and "2 new results" in page.text
    assert "logs/host1/passwords.txt" in page.text and "T <b>x</b>" in page.text
    assert "pw@" not in page.text and "t=1" not in page.text and REVEAL not in page.text
    many = Page(stix.report(RAW_RUN, [RAW_ITEM] * (stix.MAX_LINES + 5))[-1])
    assert many.text.count("entry_path:") == stix.MAX_LINES and "and 5 more" in many.text


def test_a_logins_report_has_content_with_exact_unlocked_passwords_only():
    leaks = [
        {"username": "a@corp.example", "unlocked": True, "password": "<b>&amp;*_p", "url": "x"},
        {"username": "b@corp.example", "unlocked": True, "password": "a  b", "url": "x"},
        {"username_masked": "c***", "unlocked": False, "password": "LockedPw", "username": "c@x"},
    ]
    page = Page(stix.logins_report("corp.example", "employees", leaks)[-1])
    assert page.tags == {"p", "ul", "li", "strong"}
    assert "3 leaked logins for corp.example (employees), 2 unlocked:" in page.text
    assert "password: <b>&amp;*_p (strength 0)" in page.text
    assert "password: a\\u{20}\\u{20}b (special characters shown as codes)" in page.text
    assert "c*** at ?, added ?, password: not unlocked" in page.text
    assert "LockedPw" not in page.text and "c@x" not in page.text


def test_pycti_sends_the_content(monkeypatch):
    """pycti reads x_opencti_content from the bundle and sends it as the Report's content."""
    sent = {}
    api = pycti.OpenCTIApiClient.__new__(pycti.OpenCTIApiClient)
    api.report = pycti.Report(api)
    api.stix2 = pycti.OpenCTIStix2(api)
    monkeypatch.setattr(api.report, "create", lambda **kw: sent.update(kw))
    report = stix.post_report(POST, [stix.observable("corp").id])
    obj = json.loads(stix.bundle([report]))["objects"][-1]
    api.report.import_from_stix2(stixObject=obj, extras={}, update=True)
    assert sent["content"] == report.x_opencti_content and sent["content"]
