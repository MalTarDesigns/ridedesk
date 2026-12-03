"""The weekly report as a PDF (S-16.AC-1, AC-2)."""

import io
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from pypdf import PdfReader
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig
from ridedesk.report_pdf import render_weekly_pdf
from ridedesk.reports import parse_week, weekly_report
from tests.api_helpers import Api
from tests.test_reports import VERTICALS, seed_week

W49 = parse_week("2026-W49")


@pytest.fixture
def session(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def config() -> BusinessConfig:
    return load_vertical("car_service", VERTICALS)


def text_of(pdf: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)


def test_the_pdf_holds_the_weeks_totals(session: Session, config: BusinessConfig) -> None:
    report = weekly_report(session, seed_week(session), config, W49)

    pdf = render_weekly_pdf(report, config)

    assert pdf.startswith(b"%PDF")
    text = text_of(pdf)
    assert config.profile.name in text
    assert "Nov 30 to Dec 6, 2026" in text
    # The seeded week, as asserted number by number in test_reports.py.
    assert "Bookings 5" in text
    assert "Estimated revenue $605.50" in text
    assert "Collected $505.50" in text
    assert "Card $40.00" in text  # 60.00 paid through Stripe (S-13), less a 20.00 refund
    assert "Venmo -$50.00" in text
    assert "Ali Khan 2" in text
    assert "Ben Ortiz 2" in text
    assert "Unassigned 1" in text
    assert "Average response time 20 min" in text


def test_the_pdf_shows_only_the_metrics_the_config_lists(
    session: Session, config: BusinessConfig
) -> None:
    config.reports.metrics = ["bookings"]
    report = weekly_report(session, seed_week(session), config, W49)

    text = text_of(render_weekly_pdf(report, config))

    assert "Bookings 5" in text
    assert "Estimated revenue" not in text
    assert "Collected" not in text


def test_a_name_outside_the_pdf_font_still_renders(
    session: Session, config: BusinessConfig
) -> None:
    config.profile.name = "Zoë\u2019s Cars \U0001f697"  # a curly quote and an emoji
    report = weekly_report(session, seed_week(session), config, W49)

    text = text_of(render_weekly_pdf(report, config))

    assert "Zoë?s Cars ?" in text


def test_an_empty_week_renders(session: Session, config: BusinessConfig) -> None:
    report = weekly_report(session, seed_week(session), config, parse_week("2026-W10"))

    text = text_of(render_weekly_pdf(report, config))

    assert "Bookings 0" in text
    assert "No payments recorded this week." in text


# The endpoint


@pytest.fixture
def owner(api: Api) -> Iterator[uuid.UUID]:
    with Session(api.engine) as session:
        business_id = seed_week(session).id
    api.log_in_as_owner(business_id)
    yield business_id


def download(api: Api, business_id: uuid.UUID, week: str = "2026-W49") -> Any:
    return api.client.get(f"/v1/businesses/{business_id}/reports/weekly.pdf", params={"week": week})


def test_the_owner_downloads_the_week_as_a_pdf(api: Api, owner: uuid.UUID) -> None:
    response = download(api, owner)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="weekly-report-2026-W49.pdf"'
    )
    assert response.content.startswith(b"%PDF")
    assert "Estimated revenue $605.50" in text_of(response.content)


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
