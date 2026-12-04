"""The weekly report's numbers against seeded bookings and payments (S-15.AC-1, AC-2)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ridedesk.config.loader import load_vertical
from ridedesk.config.schema import BusinessConfig
from ridedesk.models import Booking, BookingStatus, Business, Driver, Payment, PaymentKind
from ridedesk.reports import (
    WeekError,
    current_week,
    parse_week,
    week_bounds,
    week_label,
    weekly_report,
)

VERTICALS = Path(__file__).resolve().parent.parent / "verticals"
TIMEZONE = "America/New_York"
ZONE = ZoneInfo(TIMEZONE)
W49 = date(2026, 11, 30)  # Monday of 2026-W49, all in EST (UTC-5)


def local(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ZONE)


@pytest.fixture
def session(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def config() -> BusinessConfig:
    return load_vertical("car_service", VERTICALS)


def business(session: Session) -> Business:
    row = Business(
        slug=f"rep-{uuid.uuid4().hex[:8]}", name="X", timezone=TIMEZONE, vertical="car_service"
    )
    session.add(row)
    session.flush()
    return row


def ride(
    session: Session,
    owner: Business,
    pickup: str,
    *,
    created: str,
    source: str = "online",
    status: str = BookingStatus.CONFIRMED,
    trip_type: str | None = "airport",
    total: str | None = "100.00",
    owner_price: str | None = None,
    driver: Driver | None = None,
    response_seconds: int | None = None,
    approved_seconds: int | None = None,
) -> Booking:
    """A booking as the app saves it. Online approval (S-8) sets both response
    times; a phone booking (S-6) is approved at once and has no first response."""
    fields: dict[str, Any] = {"name": "Ana Ruiz", "pickup": "10 Main St"}
    if trip_type:
        fields["trip_type"] = trip_type
    created_at = local(created)
    booking = Booking(
        business_id=owner.id,
        source=source,
        status=status,
        pickup_at=local(pickup),
        ride_ends_at=local(pickup) + timedelta(hours=1),
        fields=fields,
        quote={"currency": "USD", "lines": [], "total": total} if total else None,
        quote_total=Decimal(total) if total else None,
        owner_price=Decimal(owner_price) if owner_price else None,
        flags=[],
        driver_id=driver.id if driver else None,
        created_at=created_at,
        first_response_at=(
            None if response_seconds is None else created_at + timedelta(seconds=response_seconds)
        ),
        approved_at=(
            None if approved_seconds is None else created_at + timedelta(seconds=approved_seconds)
        ),
    )
    session.add(booking)
    session.flush()
    return booking


def pay(
    session: Session,
    booking: Booking,
    method: str,
    amount: str,
    at: str,
    kind: str = "payment",
    idempotency_key: str | None = None,
    currency: str = "USD",
) -> None:
    session.add(
        Payment(
            business_id=booking.business_id,
            booking_id=booking.id,
            kind=kind,
            method=method,
            amount=Decimal(amount),
            created_at=local(at),
            currency=currency,
            idempotency_key=idempotency_key,
        )
    )


def seed_week(session: Session) -> Business:
    """One week of a business's bookings and payments, plus some just outside it."""
    owner = business(session)
    ben = Driver(business_id=owner.id, name="Ben Ortiz", phone="+1 555 0101")
    ali = Driver(business_id=owner.id, name="Ali Khan", phone="+1 555 0102")
    session.add_all([ben, ali])
    session.flush()
    airport = ride(
        session,
        owner,
        "2026-12-01T10:00",
        created="2026-11-30T09:00",
        total="120.00",
        driver=ben,
        response_seconds=600,
        approved_seconds=600,
    )
    hourly = ride(
        session,
        owner,
        "2026-12-01T18:00",
        created="2026-11-30T12:00",
        trip_type="hourly",
        total="300.00",
        driver=ben,
        response_seconds=1800,
        approved_seconds=1800,
    )
    # A phone booking as S-6 saves it: approved at once, no first response.
    by_phone = ride(
        session,
        owner,
        "2026-12-04T20:00",
        created="2026-12-01T08:00",
        source="phone",
        total="95.50",
        driver=ali,
        approved_seconds=0,
    )
    # A request still waiting, with no price and no driver.
    ride(
        session,
        owner,
        "2026-12-05T09:00",
        created="2026-12-02T15:00",
        status=BookingStatus.REQUESTED,
        trip_type="event",
        total=None,
    )
    # By phone this week, without a trip type, at the owner's own price. Even
    # with a response time of 0 it must not pull the online average down.
    early = ride(
        session,
        owner,
        "2026-12-01T07:00",
        created="2026-11-30T06:00",
        source="phone",
        trip_type=None,
        total="80.00",
        owner_price="90.00",
        driver=ali,
        response_seconds=0,
        approved_seconds=0,
    )
    # Declined: not a ride, but the owner did answer the request.
    ride(
        session,
        owner,
        "2026-12-02T12:00",
        created="2026-12-01T10:00",
        status=BookingStatus.DECLINED,
        total="200.00",
        response_seconds=1200,
    )
    cancelled = ride(
        session,
        owner,
        "2026-12-03T12:00",
        created="2026-11-20T10:00",
        source="phone",
        status=BookingStatus.CANCELLED,
        total="150.00",
    )
    # Just outside the week on both sides.
    ride(session, owner, "2026-11-29T23:30", created="2026-11-29T08:00", response_seconds=60)
    next_week = ride(
        session, owner, "2026-12-07T00:30", created="2026-12-07T00:00", response_seconds=60
    )

    pay(session, airport, "zelle", "120.00", "2026-12-01T11:00")
    pay(session, hourly, "zelle", "100.00", "2026-12-02T09:00")
    pay(session, hourly, "cash", "200.00", "2026-12-05T10:00")
    pay(session, by_phone, "cash", "95.50", "2026-12-06T23:59")
    # Paid online by card and partly refunded through Stripe, both recorded by
    # the webhook (S-13).
    pay(
        session,
        early,
        "card",
        "60.00",
        "2026-12-03T15:00",
        idempotency_key="stripe:checkout:cs_test_123",
    )
    pay(
        session,
        early,
        "card",
        "20.00",
        "2026-12-04T09:00",
        kind=PaymentKind.REFUND,
        idempotency_key="stripe:refund:re_test_123",
    )
    # A row in another currency cannot be added to USD totals, so it is left out.
    pay(session, hourly, "zelle", "999.00", "2026-12-02T10:00", currency="EUR")
    pay(session, cancelled, "venmo", "50.00", "2026-11-28T10:00")
    pay(session, cancelled, "venmo", "50.00", "2026-12-03T10:00", kind=PaymentKind.REFUND)
    pay(session, next_week, "cash", "80.00", "2026-12-07T00:01")
    session.commit()
    return owner


def test_a_week_is_read_as_an_iso_week() -> None:
    assert parse_week("2026-W49") == date(2026, 11, 30)
    assert parse_week("2026-W01") == date(2025, 12, 29)
    assert parse_week("2026-W53") == date(2026, 12, 28)  # 2026 has 53 ISO weeks
    assert week_label(date(2025, 12, 29)) == "2026-W01"


@pytest.mark.parametrize(
    "text",
    [
        "2026-49",
        "2026-W4",
        "26-W49",
        "2026-W00",
        "2025-W53",
        "",
        "0001-W01",  # outside the years a report can cover
        "9999-W52",
        "\uff12\uff10\uff12\uff16-W49",  # full-width digits, which a Unicode \d accepts
        "2026-W49\n",
    ],
)
def test_a_malformed_or_impossible_week_is_refused(text: str) -> None:
    with pytest.raises(WeekError):
        parse_week(text)


def test_the_current_week_is_the_local_one() -> None:
    # Monday 03:00 UTC is still Sunday evening in New York.
    assert current_week(datetime(2026, 11, 30, 3, tzinfo=UTC), TIMEZONE) == date(2026, 11, 23)
    assert current_week(datetime(2026, 11, 30, 5, tzinfo=UTC), TIMEZONE) == date(2026, 11, 30)


def test_a_week_across_the_autumn_change_is_169_hours() -> None:
    start, end = week_bounds(date(2026, 10, 26), TIMEZONE)
    assert start == datetime(2026, 10, 26, 4, tzinfo=UTC)  # midnight EDT
    assert end == datetime(2026, 11, 2, 5, tzinfo=UTC)  # midnight EST
    assert end - start == timedelta(hours=169)


def test_a_week_across_the_spring_change_is_167_hours() -> None:
    start, end = week_bounds(date(2027, 3, 8), TIMEZONE)
    assert start == datetime(2027, 3, 8, 5, tzinfo=UTC)
    assert end == datetime(2027, 3, 15, 4, tzinfo=UTC)
    assert end - start == timedelta(hours=167)


def test_every_number_in_a_seeded_week(session: Session, config: BusinessConfig) -> None:
    owner = seed_week(session)
    drivers = session.scalars(select(Driver).where(Driver.business_id == owner.id))
    ids = {driver.name: driver.id for driver in drivers}
    ali_id, ben_id = ids["Ali Khan"], ids["Ben Ortiz"]

    report = weekly_report(session, owner, config, W49).model_dump(mode="json")

    assert report == {
        "week": "2026-W49",
        "previous_week": "2026-W48",
        "next_week": "2026-W50",
        "starts_on": "2026-11-30",
        "ends_on": "2026-12-06",
        "timezone": TIMEZONE,
        "currency": "USD",
        "metrics": list(config.reports.metrics),
        "bookings": {
            "total": 5,
            "by_source": [
                {"source": "online", "bookings": 3},
                {"source": "phone", "bookings": 2},
            ],
        },
        # 120 + 300 + 95.50, plus the owner's 90.00 over the 80.00 quote.
        "revenue": {"estimated": "605.50", "unpriced_bookings": 1},
        "collected": {
            "total": "505.50",
            "by_method": [
                {"method": "cash", "name": "Cash", "amount": "295.50", "refunded": "0.00"},
                {"method": "zelle", "name": "Zelle", "amount": "220.00", "refunded": "0.00"},
                {"method": "card", "name": "Card", "amount": "40.00", "refunded": "20.00"},
                {"method": "venmo", "name": "Venmo", "amount": "-50.00", "refunded": "50.00"},
            ],
        },
        "by_trip_type": [
            {"key": "airport", "label": "Airport transfer", "bookings": 2},
            {"key": "event", "label": "Special event", "bookings": 1},
            {"key": "hourly", "label": "Hourly charter", "bookings": 1},
            {"key": None, "label": "Not set", "bookings": 1},
        ],
        "by_day": [
            {"date": "2026-11-30", "bookings": 0},
            {"date": "2026-12-01", "bookings": 3},
            {"date": "2026-12-02", "bookings": 0},
            {"date": "2026-12-03", "bookings": 0},
            {"date": "2026-12-04", "bookings": 1},
            {"date": "2026-12-05", "bookings": 1},
            {"date": "2026-12-06", "bookings": 0},
        ],
        # Online only: (600 + 1800 + 1200) / 3. The phone bookings are left out.
        "response_time": {"average_seconds": 1200, "answered": 3, "unanswered": 1},
        "rides_per_driver": [
            {"driver_id": str(ali_id), "name": "Ali Khan", "rides": 2},
            {"driver_id": str(ben_id), "name": "Ben Ortiz", "rides": 2},
            {"driver_id": None, "name": None, "rides": 1},
        ],
    }


def test_another_business_never_shows_in_the_report(
    session: Session, config: BusinessConfig
) -> None:
    owner = seed_week(session)
    before = weekly_report(session, owner, config, W49)

    other = seed_week(session)  # the same week again, for a second business
    after = weekly_report(session, owner, config, W49)

    assert after == before
    assert weekly_report(session, other, config, W49).bookings.total == 5


def test_an_empty_week_reports_zeros(session: Session, config: BusinessConfig) -> None:
    report = weekly_report(session, business(session), config, W49)

    assert report.bookings.total == 0
    assert report.revenue.estimated == Decimal("0.00")
    assert report.collected.total == Decimal("0.00")
    assert report.collected.by_method == []
    assert report.by_trip_type == []
    assert [day.bookings for day in report.by_day] == [0] * 7
    assert report.response_time.model_dump() == {
        "average_seconds": None,
        "answered": 0,
        "unanswered": 0,
    }
    assert report.rides_per_driver == []


def test_the_week_boundaries_hold_across_the_autumn_change(
    session: Session, config: BusinessConfig
) -> None:
    owner = business(session)
    for pickup in [
        "2026-10-25T23:45",  # Sunday before, EDT: last week
        "2026-10-26T00:15",  # Monday, EDT: this week
        "2026-11-01T23:30",  # Sunday, EST, 04:30 UTC on Monday: still this week
        "2026-11-02T00:30",  # Monday after, EST: next week
    ]:
        ride(session, owner, pickup, created="2026-10-20T09:00")
    session.commit()

    report = weekly_report(session, owner, config, date(2026, 10, 26))

    assert report.bookings.total == 2
    assert [(day.date.isoformat(), day.bookings) for day in report.by_day if day.bookings] == [
        ("2026-10-26", 1),
        ("2026-11-01", 1),
    ]


def test_the_week_boundaries_hold_across_the_spring_change(
    session: Session, config: BusinessConfig
) -> None:
    owner = business(session)
    for pickup in [
        "2027-03-07T23:45",  # Sunday before, EST: last week
        "2027-03-08T00:15",  # Monday, EST: this week
        "2027-03-14T23:30",  # Sunday, EDT since 02:00, 03:30 UTC on Monday: still this week
        "2027-03-15T00:30",  # Monday after, EDT: next week (04:30 UTC, before a fixed EST end)
    ]:
        ride(session, owner, pickup, created="2027-03-01T09:00")
    session.commit()

    report = weekly_report(session, owner, config, date(2027, 3, 8))

    assert report.bookings.total == 2
    assert [(day.date.isoformat(), day.bookings) for day in report.by_day if day.bookings] == [
        ("2027-03-08", 1),
        ("2027-03-14", 1),
    ]


def test_a_payment_late_on_sunday_counts_in_its_local_week(
    session: Session, config: BusinessConfig
) -> None:
    owner = business(session)
    booking = ride(session, owner, "2026-11-01T12:00", created="2026-10-20T09:00")
    pay(session, booking, "cash", "40.00", "2026-11-01T23:30")  # 04:30 UTC on Monday
    session.commit()

    this_week = weekly_report(session, owner, config, date(2026, 10, 26))
    next_week = weekly_report(session, owner, config, date(2026, 11, 2))

    assert this_week.collected.total == Decimal("40.00")
    assert next_week.collected.total == Decimal("0.00")
