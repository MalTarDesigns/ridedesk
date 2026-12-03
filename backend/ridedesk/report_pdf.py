"""The weekly report as a one-page PDF (S-16).

It renders the `WeeklyReport` the screen reads, with the same labels and
sections in the same order, so the PDF and the screen show the same numbers.
The AI summary is not stored, so it is not in the PDF, and the PDF never calls
the model.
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
LINE = 7  # row height in mm


def render_weekly_pdf(report: WeeklyReport, config: BusinessConfig) -> bytes:
    """The report as PDF bytes, branded with the business's name and colors."""
    branding = config.profile.branding
    pdf = _Page(branding.primary_color, branding.accent_color)
    pdf.title_block(config.profile.name, _range(report.starts_on, report.ends_on))
    for metric in report.metrics:
        section = SECTIONS.get(metric)
        if section is not None:
            section(pdf, report)
    return bytes(pdf.output())


class _Page(FPDF):
    def __init__(self, primary: str, accent: str) -> None:
        super().__init__(format="A4")
        self.primary, self.accent = primary, accent
        self.set_title("Weekly report")
        self.set_margins(18, 18)
        self.set_auto_page_break(auto=True, margin=18)
        self.add_page()

    def title_block(self, name: str, week: str) -> None:
        self.set_font("Helvetica", "B", 20)
        self.cell(text=_latin1(name), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_font("Helvetica", "", 12)
        self.set_text_color(GREY)
        self.cell(text=f"Weekly report, {week}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_text_color(BLACK)
        self._rule(self.primary, 1.2)

    def heading(self, title: str, figure: str | None = None) -> None:
        """A section title, with its headline figure on the same line."""
        self.ln(4)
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
        width = self.epw * 0.7
        self.cell(width, LINE, _latin1(label))
        self.cell(self.epw - width, LINE, _latin1(value), align="R")
        self.ln(LINE)

    def _rule(self, color: str, width: float) -> None:
        self.set_draw_color(color)
        self.set_line_width(width)
        self.line(self.l_margin, self.get_y() + 1, self.l_margin + self.epw, self.get_y() + 1)
        self.ln(3)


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
        # The same fallback as the screen until S-7 brings driver names.
        name = row.name or (f"Driver {str(row.driver_id)[:8]}" if row.driver_id else "Unassigned")
        pdf.row(name, str(row.rides))


# Keyed by the config's `reports.metrics`, the same keys the screen reads.
SECTIONS = {
    "bookings": _bookings,
    "revenue": _revenue,
    "by_payment_method": _collected,
    "response_time": _response_time,
    "busiest_days": _busiest_days,
    "by_trip_type": _by_trip_type,
    "rides_per_driver": _rides_per_driver,
}


def _money(amount: Decimal, currency: str) -> str:
    """Like the screen's en-US currency format: `$1,234.50`, `-$50.00`, `EUR 9.00`."""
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
