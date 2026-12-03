"""The weekly report as a PDF (S-16.AC-1, AC-2)."""

import io
import re
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from pypdf import PdfReader
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig
from ridedesk.report_pdf import render_weekly_pdf
from ridedesk.reports import (
    DriverRides,
    MethodAmount,
    TripTypeCount,
    WeeklyReport,
    parse_week,
    weekly_report,
)
from tests.api_helpers import Api
from tests.test_reports import VERTICALS, seed_week

W49 = parse_week("2026-W49")
# Section headings in the screen's order (weekly-report.html).
HEADINGS = [
    "Bookings",
    "Estimated revenue",
    "Collected",
    "Average response time",
    "Busiest days",
    "By trip type",
    "Rides per driver",
]
# Owner-entered names come in any script; chr() keeps the source ASCII.
CYRILLIC = "".join(map(chr, (0x0418, 0x0432, 0x0430, 0x043D)))
FOOTER = re.compile(r".*, Nov 30 to Dec 6, 2026 Page \d+ of \d+")


@pytest.fixture
def session(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def config() -> BusinessConfig:
    return load_vertical("car_service", VERTICALS)


@pytest.fixture
def report(session: Session, config: BusinessConfig) -> WeeklyReport:
    """The seeded week, as asserted number by number in test_reports.py."""
    return weekly_report(session, seed_week(session), config, W49)


def pages_of(pdf: bytes) -> list[list[str]]:
    """Each page's text lines, stripped."""
    return [
        [line.strip() for line in page.extract_text().splitlines() if line.strip()]
        for page in PdfReader(io.BytesIO(pdf)).pages
    ]


def lines_of(pdf: bytes) -> list[str]:
    return [line for page in pages_of(pdf) for line in page]


def test_the_pdf_holds_the_weeks_totals(report: WeeklyReport, config: BusinessConfig) -> None:
    pdf = render_weekly_pdf(report, config)

    assert pdf.startswith(b"%PDF")
    lines = lines_of(pdf)
    assert lines[:2] == [config.profile.name, "Weekly report, Nov 30 to Dec 6, 2026"]
    for line in [
        "Bookings 5",
        "Online 3",
        "Phone 2",
        "Estimated revenue $605.50",
        "1 booking has no price yet.",
        "Collected $505.50",
        "Cash $295.50",
        "Zelle $220.00",
        "Card $40.00",  # 60.00 paid through Stripe (S-13), less a 20.00 refund
        "Venmo -$50.00",
        "Average response time 20 min",
        "Tue, Dec 1 (busiest) 3",
        "Ali Khan 2",
        "Ben Ortiz 2",
        "Unassigned 1",
        f"{config.profile.name}, Nov 30 to Dec 6, 2026 Page 1 of 1",
    ]:
        assert line in lines


def test_sections_follow_the_screens_order_whatever_the_config_order(
    report: WeeklyReport, config: BusinessConfig
) -> None:
    report = report.model_copy(update={"metrics": list(reversed(report.metrics))})

    lines = lines_of(render_weekly_pdf(report, config))

    first = [next(i for i, line in enumerate(lines) if line.startswith(h)) for h in HEADINGS]
    assert first == sorted(first)


def test_the_pdf_shows_only_the_metrics_the_config_lists(
    report: WeeklyReport, config: BusinessConfig
) -> None:
    report = report.model_copy(update={"metrics": ["bookings"]})

    lines = lines_of(render_weekly_pdf(report, config))

    assert "Bookings 5" in lines
    assert not any(line.startswith(("Estimated revenue", "Collected")) for line in lines)


def test_text_outside_the_pdf_font_still_renders(
    report: WeeklyReport, config: BusinessConfig
) -> None:
    # Owner-entered text: a curly quote, Cyrillic, a dash, the euro sign and emoji.
    config.profile.name = f"Zo\xeb{chr(0x2019)}s Cars {chr(0x1F697)}"
    collected = report.collected.model_copy(
        update={
            "by_method": [
                MethodAmount(
                    method="card",
                    name=f"Card {chr(0x20AC)}",
                    amount=Decimal(40),
                    refunded=Decimal(0),
                )
            ]
        }
    )
    report = report.model_copy(
        update={
            "rides_per_driver": [
                DriverRides(driver_id=uuid.uuid4(), name=f"{CYRILLIC} {chr(0x2014)} B", rides=2)
            ],
            "collected": collected,
            "by_trip_type": [TripTypeCount(key="x", label=f"Airport {chr(0x2708)}", bookings=5)],
        }
    )

    lines = lines_of(render_weekly_pdf(report, config))

    assert lines[0] == "Zo\xeb?s Cars ?"
    assert "???? ? B 2" in lines
    assert "Card ? $40.00" in lines
    assert "Airport ? 5" in lines


def test_a_long_label_is_cut_short_and_keeps_its_count_on_the_line(
    report: WeeklyReport, config: BusinessConfig
) -> None:
    long_name = "A" * 120
    report = report.model_copy(
        update={"rides_per_driver": [DriverRides(driver_id=uuid.uuid4(), name=long_name, rides=3)]}
    )

    lines = lines_of(render_weekly_pdf(report, config))

    row = next(line for line in lines if line.startswith("AAAA"))
    assert re.fullmatch(r"A+\.\.\. 3", row)
    assert len(row) < len(long_name)


def test_a_long_business_name_wraps(report: WeeklyReport, config: BusinessConfig) -> None:
    config.profile.name = " ".join(["Metropolitan Executive Chauffeured Transportation"] * 3)

    lines = lines_of(render_weekly_pdf(report, config))

    title = lines[: lines.index("Weekly report, Nov 30 to Dec 6, 2026")]
    assert len(title) > 1
    assert " ".join(title) == config.profile.name


def test_a_long_week_runs_over_pages_with_every_row(
    report: WeeklyReport, config: BusinessConfig
) -> None:
    drivers = [
        DriverRides(driver_id=uuid.uuid4(), name=f"Driver {n:03d}", rides=n) for n in range(100)
    ]
    report = report.model_copy(update={"rides_per_driver": drivers})

    pages = pages_of(render_weekly_pdf(report, config))

    assert len(pages) >= 3
    lines = [line for page in pages for line in page]
    for n in range(100):
        assert f"Driver {n:03d} {n}" in lines
    for number, page in enumerate(pages, start=1):
        footer = f"{config.profile.name}, Nov 30 to Dec 6, 2026 Page {number} of {len(pages)}"
        assert footer in page


@pytest.mark.parametrize("trip_types", range(45))
def test_a_heading_never_ends_a_page(
    report: WeeklyReport, config: BusinessConfig, trip_types: int
) -> None:
    # Each trip type pushes the later headings one row down the page.
    rows = [TripTypeCount(key=f"t{n}", label=f"Trip {n}", bookings=1) for n in range(trip_types)]
    report = report.model_copy(update={"by_trip_type": rows})

    pages = pages_of(render_weekly_pdf(report, config))

    for page in pages[:-1]:
        body = [line for line in page if not FOOTER.fullmatch(line)]
        assert not any(body[-1].startswith(heading) for heading in HEADINGS), page


def test_an_empty_week_renders(session: Session, config: BusinessConfig) -> None:
    report = weekly_report(session, seed_week(session), config, parse_week("2026-W10"))

    lines = lines_of(render_weekly_pdf(report, config))

    assert "Bookings 0" in lines
    assert "No payments recorded this week." in lines


# The endpoint


@pytest.fixture
def owner(api: Api) -> Iterator[uuid.UUID]:
    with Session(api.engine) as session:
        business_id = seed_week(session).id
    api.log_in_as_owner(business_id)
    yield business_id


def download(api: Api, business_id: uuid.UUID, week: str = "2026-W49") -> Any:
    return api.client.get(f"/v1/businesses/{business_id}/reports/weekly/pdf", params={"week": week})


def test_the_owner_downloads_the_week_as_a_pdf(api: Api, owner: uuid.UUID) -> None:
    response = download(api, owner)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="weekly-report-2026-W49.pdf"'
    )
    assert response.content.startswith(b"%PDF")


def test_the_pdf_shows_the_same_numbers_as_the_json_report(api: Api, owner: uuid.UUID) -> None:
    body = api.client.get(
        f"/v1/businesses/{owner}/reports/weekly", params={"week": "2026-W49"}
    ).json()

    lines = lines_of(download(api, owner).content)

    def money(amount: str) -> str:
        value = Decimal(amount)
        return f"{'-' if value < 0 else ''}${abs(value):,.2f}"

    expected = [
        f"Bookings {body['bookings']['total']}",
        f"Estimated revenue {money(body['revenue']['estimated'])}",
        f"Collected {money(body['collected']['total'])}",
        *(f"{row['name']} {money(row['amount'])}" for row in body["collected"]["by_method"]),
        *(f"{row['label']} {row['bookings']}" for row in body["by_trip_type"]),
        *(f"{row['name'] or 'Unassigned'} {row['rides']}" for row in body["rides_per_driver"]),
    ]
    assert [line for line in expected if line not in lines] == []


def test_the_pdf_needs_the_owner(api: Api) -> None:
    with Session(api.engine) as session:
        business_id = seed_week(session).id

    assert download(api, business_id).status_code == 401


def test_an_owner_cannot_download_another_business_report(api: Api, owner: uuid.UUID) -> None:
    with Session(api.engine) as session:
        other = seed_week(session).id

    assert download(api, other).status_code == 404


def test_a_bad_week_is_unprocessable(api: Api, owner: uuid.UUID) -> None:
    response = download(api, owner, "2026-W54")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "week"]
