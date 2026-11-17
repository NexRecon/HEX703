from service_reporting.layout import Report


def test_report_renders_a_pdf_with_arabic_text_and_page_numbers(tmp_path):
    r = Report("Test report")
    r.heading("Heading \u0633\u0648\u0631\u064a\u0627")
    r.row("Empty value", "")
    r.para("hash " + "a" * 64)  # a long value wraps by character
    r.table(["A", "B"], [["1", None]] * 80, [40, 40])  # spills onto more pages
    out = r.save(tmp_path / "x" / "r.pdf")
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and r.pdf.page_no() >= 2


def test_empty_table_says_nothing_found(tmp_path):
    r = Report("Empty")
    calls = []
    r.para = calls.append
    r.table(["A"], [], [40])
    assert calls == ["Nothing found."]
