"""The weekly report as a PDF (S-16).

It renders the `WeeklyReport` the screen reads, with the same labels and
sections in the same order, so the PDF and the screen show the same numbers.
The AI summary is not stored, so it is not in the PDF, and the PDF never calls
the model. A normal week fits on one A4 page; a long one runs on, with each
section heading kept with its first row and a footer on every page.
"""

from datetime import date
from decimal import Decimal

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from ridedesk.config.schema import BusinessConfig
from ridedesk.reports import WeeklyReport

SOURCE_LABELS = {"online": "Online", "phone": "Phone"}
BLACK = "#000000"
GREY = "#555555"
MARGIN = 18  # mm
LINE = 6  # row height in mm, so a normal week fits on one A4 page
HEADING_GAP = 4
RULE_GAP = 3
ELLIPSIS = "..."  # the built-in fonts have no single-character ellipsis


def render_weekly_pdf(report: WeeklyReport, config: BusinessConfig) -> bytes:
    """The report as PDF bytes, with the business's name and branding colors."""
    branding = config.profile.branding
    week = _range(report.starts_on, report.ends_on)
    pdf = _Page(config.profile.name, week, branding.primary_color, branding.accent_color)
    pdf.title_block()
    for metric, section in SECTIONS:
        if metric in report.metrics:
            section(pdf, report)
    return bytes(pdf.output())


class _Page(FPDF):
    def __init__(self, business: str, week: str, primary: str, accent: str) -> None:
        super().__init__(format="A4")
        self.business, self.week = _latin1(business), week
        # Colors draw the rules only, so text stays readable whatever the brand colors.
        self.primary, self.accent = primary, accent
        self.set_title("Weekly report")
        self.set_margins(MARGIN, MARGIN)
        self.set_auto_page_break(auto=True, margin=MARGIN)
        self.add_page()

    def footer(self) -> None:
        """Business, week and page number on every page, inside the bottom margin."""
        self.set_y(-MARGIN + 6)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(GREY)
        page = f"Page {self.page_no()} of {{nb}}"
        page_width = self.get_string_width(f"Page {self.page_no()} of 999") + 2 * self.c_margin
        width = self.epw - page_width
        self.cell(width, LINE, self._fit(f"{self.business}, {self.week}", width))
        self.cell(page_width, LINE, page, align="R")
        self.set_text_color(BLACK)

    def title_block(self) -> None:
        self.set_font("Helvetica", "B", 20)
        self.multi_cell(0, 9, self.business, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_font("Helvetica", "", 12)
        self.set_text_color(GREY)
        self.cell(text=f"Weekly report, {self.week}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(BLACK)
        self._rule(self.primary, 1.2)

    def heading(self, title: str, figure: str | None = None) -> None:
        """A section title, with its headline figure on the same line.

        Starts a new page when the title, its rule and a first row would not
        fit, so a heading never ends a page on its own.
        """
        if self.will_page_break(HEADING_GAP + LINE + RULE_GAP + LINE):
            self.add_page()
        else:
            self.ln(HEADING_GAP)
        self.set_font("Helvetica", "B", 13)
        self._pair(title, figure or "")
        self._rule(self.accent, 0.4)
        self.set_font("Helvetica", "", 11)

    def row(self, label: str, value: str) -> None:
        self._pair(label, value)

    def note(self, text: str) -> None:
        self.set_text_color(GREY)
        self.multi_cell(0, LINE, _latin1(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(BLACK)

    def _pair(self, label: str, value: str) -> None:
        """One line: the label, cut short to its column, and the value on the right."""
        width = self.epw * 0.7
        self.cell(width, LINE, self._fit(label, width))
        self.cell(self.epw - width, LINE, self._fit(value, self.epw - width), align="R")
        self.ln(LINE)

    def _fit(self, text: str, width: float) -> str:
        """The text, cut with an ellipsis when it is wider than a cell of `width`."""
        text = _latin1(text)
        room = width - 2 * self.c_margin
        if self.get_string_width(text) <= room:
            return text
        while text and self.get_string_width(text.rstrip() + ELLIPSIS) > room:
            text = text[:-1]
        return text.rstrip() + ELLIPSIS

    def _rule(self, color: str, width: float) -> None:
        # Only drawn after a title or a heading that heading() made room for, so
        # it never lands in the bottom margin.
        self.set_draw_color(color)
        self.set_line_width(width)
        self.line(self.l_margin, self.get_y() + 1, self.l_margin + self.epw, self.get_y() + 1)
        self.ln(RULE_GAP)


def _bookings(pdf: _Page, report: WeeklyReport) -> None:
    pdf.heading("Bookings", str(report.bookings.total))
    for row in report.bookings.by_source:
        pdf.row(SOURCE_LABELS.get(row.source, row.source), str(row.bookings))


def _revenue(pdf: _Page, report: WeeklyReport) -> None:
    pdf.heading("Estimated revenue", _money(report.revenue.estimated, report.currency))
    unpriced = report.revenue.unpriced_bookings
    if unpriced:
        pdf.note(f"{unpriced} {'booking has' if unpriced == 1 else 'bookings have'} no price yet.")


def _collected(pdf: _Page, report: WeeklyReport) -> None:
    pdf.heading("Collected", _money(report.collected.total, report.currency))
    if not report.collected.by_method:
        pdf.note("No payments recorded this week.")
    for row in report.collected.by_method:
        pdf.row(row.name, _money(row.amount, report.currency))


def _response_time(pdf: _Page, report: WeeklyReport) -> None:
    response = report.response_time
    if response.average_seconds is None:
        pdf.heading("Average response time")
        pending = f" Unanswered: {response.unanswered}." if response.unanswered else ""
        pdf.note(f"No online request received this week has been answered yet.{pending}")
        return
    pdf.heading("Average response time", _duration(response.average_seconds))
    pdf.note(
        f"Online requests answered: {response.answered}. Still unanswered: {response.unanswered}."
    )


def _busiest_days(pdf: _Page, report: WeeklyReport) -> None:
    pdf.heading("Busiest days")
    busiest = max(day.bookings for day in report.by_day)
    for day in report.by_day:
        mark = " (busiest)" if busiest and day.bookings == busiest else ""
        pdf.row(f"{day.date:%a, %b} {day.date.day}{mark}", str(day.bookings))


def _by_trip_type(pdf: _Page, report: WeeklyReport) -> None:
    pdf.heading("By trip type")
    if not report.by_trip_type:
        pdf.note("No rides this week.")
    for row in report.by_trip_type:
        pdf.row(row.label, str(row.bookings))


def _rides_per_driver(pdf: _Page, report: WeeklyReport) -> None:
    pdf.heading("Rides per driver")
    if not report.rides_per_driver:
        pdf.note("No rides this week.")
    for row in report.rides_per_driver:
        pdf.row(row.name or "Unassigned", str(row.rides))


# In the screen's order (weekly-report.html), keyed by the config's
# `reports.metrics`, which picks the sections but not their order.
SECTIONS = (
    ("bookings", _bookings),
    ("revenue", _revenue),
    ("by_payment_method", _collected),
    ("response_time", _response_time),
    ("busiest_days", _busiest_days),
    ("by_trip_type", _by_trip_type),
    ("rides_per_driver", _rides_per_driver),
)


def _money(amount: Decimal, currency: str) -> str:
    """`$1,234.50` and `-$50.00` for USD, as the screen writes them.

    Any other currency prints its ISO code and two decimals (`EUR 1,234.50`):
    amounts are stored to the cent, and the built-in font has no euro sign. The
    screen uses the currency's own symbol and minor units there instead.
    """
    sign = "-" if amount < 0 else ""
    symbol = "$" if currency == "USD" else f"{currency} "
    return f"{sign}{symbol}{abs(amount):,.2f}"


def _duration(seconds: int) -> str:
    """Like the screen: `Under a minute`, `20 min`, `1 h`, `1 h 5 min`."""
    if seconds < 60:
        return "Under a minute"
    minutes = (seconds + 30) // 60  # Math.round, not Python's round half to even
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def _range(start: date, end: date) -> str:
    return f"{start:%b} {start.day} to {end:%b} {end.day}, {end.year}"


def _latin1(text: str) -> str:
    """The built-in PDF fonts cover Latin-1 only: anything else becomes `?`."""
    return text.encode("latin-1", "replace").decode("latin-1")
