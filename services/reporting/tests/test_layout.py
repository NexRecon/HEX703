from service_reporting.layout import Report


def test_report_renders_a_pdf_with_arabic_text_and_page_numbers(tmp_path):
    r = Report("Test report", "TLP:GREEN")
    r.heading("Heading \u0633\u0648\u0631\u064a\u0627")
    r.row("Empty value", "")
    r.para("hash " + "a" * 64)  # a long value wraps by character
    r.table(["A", "B"], [["1", None]] * 80, [40, 40])  # spills onto more pages
    out = r.save(tmp_path / "x" / "r.pdf")
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and r.pdf.page_no() >= 2


def test_empty_table_says_nothing_found(tmp_path):
    r = Report("Empty", "TLP:GREEN")
    calls = []
    r.para = calls.append
    r.table(["A"], [], [40])
    assert calls == ["Nothing found."]


def test_arabic_report_is_laid_out_right_to_left(tmp_path):
    r = Report("\u062a\u0642\u0631\u064a\u0631", "TLP:GREEN", lang="ar")
    assert r.rtl and r.align == "R"
    assert r.pdf.text_shaping["direction"].value == "RTL"
    seen = {}

    class Table:
        def __init__(self, **kw):
            seen.update(kw, rows=[])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def row(self, cells):
            seen["rows"].append(cells)

    r.pdf.table = Table
    r.table(["CVE", "CVSS"], [["CVE-2026-1", 9.8]], [60, 40])
    assert seen["rows"] == [["CVSS", "CVE"], ["9.8", "CVE-2026-1"]]  # first column on the right
    assert seen["col_widths"] == [40, 60] and seen["text_align"] == "R"


def test_arabic_row_puts_the_label_at_the_right_margin():
    r = Report("x", "TLP:GREEN", lang="ar")
    at = []
    cell = r.pdf.cell
    r.pdf.cell = lambda *a, **k: (at.append(r.pdf.get_x()), cell(*a, **k))[1]
    r.row("label", "value", label_w=50)
    assert at[0] == r.pdf.w - r.pdf.r_margin - 50


def test_row_wraps_by_word_unless_a_word_is_too_long():
    r = Report("x", "TLP:GREEN")
    modes = []
    multi = r.pdf.multi_cell
    r.pdf.multi_cell = lambda *a, **k: (modes.append(k["wrapmode"]), multi(*a, **k))[1]
    r.row("action", "apply the vendor fix " * 20)  # long sentence of short words
    r.row("link", "https://example.org/" + "a" * 60)  # one word longer than 40 characters
    assert modes == ["WORD", "CHAR"]
