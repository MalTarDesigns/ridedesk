"""The facts the summary model sees, and the check that it invents no numbers."""

import json
from collections.abc import Iterator
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig
from ridedesk.report_summary import facts, invented_numbers, numbers_in
from ridedesk.reports import weekly_report
from tests.test_reports import VERTICALS, W49, seed_week


@pytest.fixture
def session(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def config() -> BusinessConfig:
    return load_vertical("car_service", VERTICALS)


def test_numbers_are_read_as_decimals_and_dates_are_skipped() -> None:
    assert numbers_in("1,234.50 and 560 on 2026-12-01") == {Decimal("1234.5"), Decimal("560")}


def test_the_same_number_written_differently_is_not_invented() -> None:
    data = {"estimated": "560.00", "average_minutes": 20.0, "total": "1234.50"}

    assert (
        invented_numbers("560 estimated, 1,234.50 in total, replies in 20 minutes", data) == set()
    )
    assert invented_numbers("561 estimated, 25% more", data) == {Decimal("561"), Decimal("25")}


def test_a_number_found_only_inside_a_date_is_invented() -> None:
    data = {
        "week": "2026-11-30 to 2026-12-06",
        "bookings": {"total": 5},
        "busiest_days": [{"day": "Sunday 2026-12-06", "bookings": 0}],
    }

    # 6 is in the dates, not in the numbers: the summary is wrong about the week.
    assert invented_numbers("6 bookings this week.", data) == {Decimal("6")}
    # A date the summary repeats is not a number it states.
    assert invented_numbers("5 bookings in the week of 2026-11-30.", data) == set()


def test_the_facts_hold_only_the_configured_metrics(
    session: Session, config: BusinessConfig
) -> None:
    report = weekly_report(session, seed_week(session), config, W49)

    assert list(facts(report)) == ["week", "currency", *config.reports.metrics]
    narrow = report.model_copy(update={"metrics": ["bookings", "revenue"]})
    assert list(facts(narrow)) == ["week", "currency", "bookings", "revenue"]


def test_the_facts_carry_response_time_in_minutes_and_driver_names_not_ids(
    session: Session, config: BusinessConfig
) -> None:
    report = weekly_report(session, seed_week(session), config, W49)

    data = facts(report)

    assert data["by_payment_method"]["by_method"][-2:] == [
        {"method": "Card", "amount": "40.00", "refunded": "20.00"},
        {"method": "Venmo", "amount": "-50.00", "refunded": "50.00"},
    ]
    assert data["response_time"] == {"average_minutes": 20.0, "answered": 3, "unanswered": 1}
    assert data["rides_per_driver"] == [
        {"driver": "Ali Khan", "rides": 2},
        {"driver": "Ben Ortiz", "rides": 2},
        {"driver": "Unassigned", "rides": 1},
    ]
    assert "driver_id" not in json.dumps(data)
