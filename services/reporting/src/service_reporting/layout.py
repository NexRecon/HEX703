"""The page every HEX703 report shares: signature header and footer, open fonts, building blocks.

Mechanics only (ported in spirit from hex-platform reporting/report_layout.py, D8); a report
module decides what to say. Rules kept from there: a label and its value share one line, a
heading is never left alone at the foot of a page, long values (hashes, URLs) wrap by
character instead of being cut. Fonts are Noto (OFL): Noto Sans for Latin, Noto Naskh Arabic
as the automatic fallback for Arabic, shaped with HarfBuzz, so Arabic text renders joined and
in order. Arabic reports (#19) are right-to-left pages: text right-aligned, a label right of its
value, table columns mirrored, and right-to-left as the base direction (Latin runs such as CVE
ids keep their own order).
"""

import os
from datetime import UTC, datetime
from pathlib import Path

from fpdf import FPDF

from hex_common.i18n import t

FONT_DIR = "/usr/share/fonts/truetype/noto"  # Debian fonts-noto-core; the image copies them here
FONTS = {
    "sans": ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf"),
    "arabic": ("NotoNaskhArabic-Regular.ttf", "NotoNaskhArabic-Bold.ttf"),
}
BRAND = (20, 60, 110)  # header rule and headings
RTL = {"ar"}  # languages laid out right to left


class Report:
    def __init__(self, title: str, lang: str = "en", marking: str | None = None):
        self.lang, self.title = lang, title
        self.rtl = lang in RTL
        self.align = "R" if self.rtl else "L"
        marking = marking or os.environ.get("REPORT_MARKING", "TLP:AMBER")
        made = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
        footer = t("report.footer", lang, date=made, marking=marking)
        report = self

        class _PDF(FPDF):
            def header(pdf):
                pdf.set_font("sans", "B", 13)
                pdf.set_text_color(*BRAND)
                y = pdf.get_y()  # wordmark at the start of the line, title at its end
                pdf.cell(0, 8, t("app.name", lang), align=report.align)
                pdf.set_font("sans", "", 9)
                pdf.set_text_color(90, 90, 90)
                pdf.set_xy(pdf.l_margin, y)
                pdf.cell(0, 8, report.title, align="L" if report.rtl else "R",
                         new_x="LMARGIN", new_y="NEXT")  # fmt: skip
                pdf.set_draw_color(*BRAND)
                pdf.set_line_width(0.6)
                pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
                pdf.ln(4)
                pdf.set_text_color(0, 0, 0)

            def footer(pdf):
                pdf.set_y(-12)
                pdf.set_font("sans", "", 7.5)
                pdf.set_text_color(110, 110, 110)
                page = t("report.page", lang, page=pdf.page_no(), pages="{nb}")
                pdf.cell(0, 5, f"{footer}   |   {page}", align="C")

        self.pdf = _PDF()
        self.pdf.set_auto_page_break(True, margin=18)
        self.pdf.set_margins(14, 14, 14)
        font_dir = Path(os.environ.get("REPORT_FONT_DIR", FONT_DIR))
        for family, (regular, bold) in FONTS.items():
            self.pdf.add_font(family, "", font_dir / regular)
            self.pdf.add_font(family, "B", font_dir / bold)
        self.pdf.set_fallback_fonts(["arabic"])
        self.pdf.set_text_shaping(True, direction="rtl" if self.rtl else "ltr")
        self.pdf.set_title(title)
        self.pdf.set_author(t("app.name", lang))
        self.pdf.add_page()

    def need(self, mm: float) -> None:
        """Start a new page rather than leave a heading alone at the foot of one."""
        if self.pdf.get_y() + mm > self.pdf.h - self.pdf.b_margin:
            self.pdf.add_page()

    def heading(self, text: str, size: float = 13) -> None:
        self.need(22)
        self.pdf.ln(2)
        self.pdf.set_font("sans", "B", size)
        self.pdf.set_text_color(*BRAND)
        self.pdf.multi_cell(0, 7, text, align=self.align, new_x="LMARGIN", new_y="NEXT")
        self.pdf.set_text_color(0, 0, 0)
        self.pdf.ln(1)

    def para(self, text: str, size: float = 10) -> None:
        self.pdf.set_font("sans", "", size)
        wrap = "CHAR" if any(len(w) > 60 for w in text.split()) else "WORD"
        self.pdf.multi_cell(
            0, 5.5, text, align=self.align, wrapmode=wrap, new_x="LMARGIN", new_y="NEXT"
        )
        self.pdf.ln(1)

    def row(self, label: str, value, label_w: float = 50) -> None:
        """A label and its value on one line; an empty value shows as a dash, never blank."""
        self.need(7)
        pdf, y = self.pdf, self.pdf.get_y()
        pdf.set_font("sans", "B", 9.5)
        if self.rtl:  # label at the right margin, value fills the line to its left
            pdf.set_xy(pdf.w - pdf.r_margin - label_w, y)
        pdf.cell(label_w, 6, label, align=self.align)
        pdf.set_font("sans", "", 9.5)
        text = str(value) if value not in (None, "") else "-"
        if self.rtl:
            pdf.set_xy(pdf.l_margin, y)
        wrap = "CHAR" if any(len(w) > 40 for w in text.split()) else "WORD"  # long ids/URLs
        pdf.multi_cell(pdf.epw - label_w, 6, text, align=self.align, wrapmode=wrap,
                       new_x="LMARGIN", new_y="NEXT")  # fmt: skip

    def table(self, headings: list[str], rows: list[list], widths: list[float]) -> None:
        """A simple table; rows repeat no header on later pages (keep tables short)."""
        if not rows:
            self.para(t("report.none", self.lang))
            return
        if self.rtl:  # first column on the right
            headings, widths = headings[::-1], widths[::-1]
            rows = [r[::-1] for r in rows]
        self.need(14)
        self.pdf.set_font("sans", "", 8.5)
        with self.pdf.table(col_widths=widths, line_height=5, first_row_as_headings=True,
                            text_align=self.align, align=self.align) as tbl:  # fmt: skip
            tbl.row(headings)
            for r in rows:
                tbl.row(["-" if v in (None, "") else str(v) for v in r])
        self.pdf.ln(3)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.pdf.output(str(path))
        return path
