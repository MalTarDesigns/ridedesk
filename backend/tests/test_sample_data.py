"""seed-demo --sample-data: every dashboard screen gets data, made through the real code paths."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session

from ridedesk import sample_data
from ridedesk.adapters.registry import build_adapters
from ridedesk.cli import DEMO_SLUG, check_sample_data_settings, main
from ridedesk.config.loader import resolve_config
from ridedesk.drivers import needs_driver
from ridedesk.messages import CONFIRMATION, REMINDER
from ridedesk.models import (
    AiCall,
    Booking,
    BookingSource,
    BookingStatus,
    Business,
    Driver,
    Message,
    MessageStatus,
    Payment,
)
from ridedesk.reports import current_week, weekly_report
from ridedesk.sample_data import add_sample_data
from ridedesk.settings import Settings
from tests.factories import suite_settings

PASSWORD = "a long sample password"  # noqa: S105  (a test fixture, not a secret)
SEED = ["seed-demo", "--email", "sample-owner@example.com", "--vertical", "car_service"]
# A Thursday, 11:00 in New York, far from the dates other tests use.
NOW = datetime(2031, 6, 12, 15, 0, tzinfo=UTC)
TIMEZONE = "America/New_York"


@pytest.fixture
def settings(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("RIDEDESK_OWNER_PASSWORD", PASSWORD)
    return suite_settings(database_url=database_url)


@pytest.fixture
def db(database_url: str) -> Iterator[Session]:
    engine = create_engine(database_url)
    with Session(engine) as session:
        # The demo business is shared by slug across the suite; start each test without it.
        session.execute(delete(Business).where(Business.slug == DEMO_SLUG))
        session.commit()
        yield session
    engine.dispose()


@pytest.fixture
def demo(settings: Settings, db: Session) -> Business:
    """The demo business with the sample data added at NOW."""
    return seed_at(db, settings, NOW)


def bookings(db: Session, business: Business) -> list[Booking]:
    return list(db.scalars(select(Booking).where(Booking.business_id == business.id)))


def by_name(rows: list[Booking]) -> dict[str, Booking]:
    return {booking.fields["name"]: booking for booking in rows}


def booking_count(db: Session) -> int:
    query = select(func.count()).select_from(Booking).join(Business)
    return db.scalar(query.where(Business.slug == DEMO_SLUG)) or 0


def driver_count(db: Session) -> int:
    query = select(func.count()).select_from(Driver).join(Business)
    return db.scalar(query.where(Business.slug == DEMO_SLUG)) or 0


def seed_at(db: Session, settings: Settings, now: datetime) -> Business:
    assert main(SEED, settings) == 0
    business = db.scalars(select(Business).where(Business.slug == DEMO_SLUG)).one()
    adapters = build_adapters(settings)
    try:
        add_sample_data(db, business, adapters, settings.verticals_dir, now)
    finally:
        adapters.close()
    return business


def test_the_drivers_screen_has_three_active_drivers_and_one_deactivated(
    demo: Business, db: Session
) -> None:
    drivers = db.scalars(select(Driver).where(Driver.business_id == demo.id)).all()

    assert sorted(driver.active for driver in drivers) == [False, True, True, True]


def test_the_inbox_holds_three_requests_with_their_flags(demo: Business, db: Session) -> None:
    requests = by_name([b for b in bookings(db, demo) if b.status == BookingStatus.REQUESTED])

    flags = {name: {flag["key"] for flag in b.flags} for name, b in requests.items()}
    assert flags == {
        "Jordan Ellis": set(),
        "Kwame Mensah": {"large_group", "after_hours"},
        "Sofia Marin": set(),
    }
    assert all(b.source == BookingSource.ONLINE for b in requests.values())
    # Unusual requests (a large group, free text) get a drafted reply; the plain one does not.
    assert requests["Jordan Ellis"].ai_suggestion is None
    for name in ("Kwame Mensah", "Sofia Marin"):
        suggestion = requests[name].ai_suggestion
        assert suggestion is not None
        assert suggestion["status"] == "ready"
        assert suggestion["reply"]
    wedding = requests["Sofia Marin"].ai_suggestion
    assert wedding is not None
    assert {flag["key"] for flag in wedding["flags"]} == {"wedding", "multi_stop"}


def test_one_request_is_declined_and_one_approved_with_its_confirmation(
    demo: Business, db: Session
) -> None:
    rows = by_name(bookings(db, demo))

    assert rows["Hannah Lowe"].status == BookingStatus.DECLINED
    approved = rows["Ravi Patel"]
    assert approved.status == BookingStatus.CONFIRMED
    assert approved.source == BookingSource.ONLINE
    assert approved.approved_at == NOW
    [confirmation] = db.scalars(select(Message).where(Message.booking_id == approved.id)).all()
    assert confirmation.type == CONFIRMATION
    assert confirmation.status == MessageStatus.SENT


def test_tomorrows_ride_needs_a_driver_and_has_a_pending_reminder(
    demo: Business, db: Session
) -> None:
    ride = by_name(bookings(db, demo))["Mei Chen"]

    assert ride.source == BookingSource.PHONE
    assert ride.status == BookingStatus.CONFIRMED
    assert needs_driver(ride, warning_hours=24, now=NOW)
    [reminder] = db.scalars(select(Message).where(Message.booking_id == ride.id)).all()
    assert reminder.type == REMINDER
    assert reminder.status == MessageStatus.PENDING


def test_upcoming_rides_have_a_driver_a_deposit_and_an_owner_price(
    demo: Business, db: Session
) -> None:
    rows = by_name(bookings(db, demo))
    deposit_ride, priced_ride = rows["Owen Brooks"], rows["Lucia Moreno"]

    assert deposit_ride.driver_id is not None
    [deposit] = db.scalars(select(Payment).where(Payment.booking_id == deposit_ride.id)).all()
    assert deposit_ride.quote_total is not None
    assert (deposit.method, deposit.amount) == (
        "zelle",
        (deposit_ride.quote_total * Decimal("0.25")).quantize(Decimal("0.01")),
    )
    assert priced_ride.owner_price is not None
    assert priced_ride.owner_price != priced_ride.quote_total
    [paid] = db.scalars(select(Payment).where(Payment.booking_id == priced_ride.id)).all()
    assert (paid.method, paid.amount) == ("cash", priced_ride.owner_price)
    # Tomorrow, in 3 days and next week: none so far out that it leaves the next 10 days.
    for ride in (rows["Mei Chen"], deposit_ride, priced_ride):
        assert NOW < ride.pickup_at < NOW + timedelta(days=10)


def test_last_weeks_report_shows_eight_rides_with_response_times_and_revenue(
    demo: Business, db: Session, settings: Settings
) -> None:
    config = resolve_config(db, demo, settings.verticals_dir)
    last_week = current_week(NOW, TIMEZONE) - timedelta(days=7)

    report = weekly_report(db, demo, config, last_week)

    assert report.bookings.total == 8
    assert sum(day.bookings > 0 for day in report.by_day) == 5
    assert report.revenue.unpriced_bookings == 0
    assert report.response_time.answered == 4
    assert report.response_time.unanswered == 0
    assert report.response_time.average_seconds is not None
    assert 9 * 60 < report.response_time.average_seconds < 3 * 60 * 60
    assert {row.method for row in report.collected.by_method} == {"zelle", "cash_app", "cash"}
    # One ride is unpaid, so less was collected than the rides are worth.
    assert report.collected.total < report.revenue.estimated
    assert len(report.by_trip_type) >= 4
    assert len(report.rides_per_driver) == 3


def test_the_ai_call_log_shows_the_drafts_and_a_quick_add_parse_by_the_mock_model(
    demo: Business, db: Session
) -> None:
    calls = db.scalars(select(AiCall).where(AiCall.business_id == demo.id)).all()

    assert sorted(call.purpose for call in calls) == [
        "inbox_suggestion",
        "inbox_suggestion",
        "intake_parse",
    ]
    assert {(call.model, call.status) for call in calls} == {("mock", "ok")}


def test_a_second_run_changes_nothing(demo: Business, db: Session, settings: Settings) -> None:
    before = booking_count(db)
    adapters = build_adapters(settings)
    try:
        message = add_sample_data(db, demo, adapters, settings.verticals_dir, NOW)
    finally:
        adapters.close()

    assert "already has sample data" in message
    assert booking_count(db) == before


def test_the_flag_adds_sample_data_once_even_when_the_owner_exists(
    settings: Settings, db: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(SEED, settings) == 0  # the owner exists before the flag is used

    assert main([*SEED, "--sample-data"], settings) == 0
    added = booking_count(db)
    assert main([*SEED, "--sample-data"], settings) == 0

    assert added == 16
    assert booking_count(db) == added
    assert "already has sample data" in capsys.readouterr().out


def test_seed_demo_without_the_flag_adds_no_bookings(settings: Settings, db: Session) -> None:
    assert main(SEED, settings) == 0

    assert booking_count(db) == 0


def test_the_sample_data_reminds_no_other_business(settings: Settings, db: Session) -> None:
    other = Business(
        slug="sample-neighbor", name="Other Rides", timezone=TIMEZONE, vertical="car_service"
    )
    db.add(other)
    db.flush()
    pickup_at = NOW + timedelta(hours=6)
    their_ride = Booking(
        business_id=other.id,
        source=BookingSource.PHONE,
        status=BookingStatus.CONFIRMED,
        pickup_at=pickup_at,
        ride_ends_at=pickup_at + timedelta(hours=1),
        fields={"name": "Pat Doyle", "email": "pat@example.com", "pickup": "1 Main St"},
        flags=[],
    )
    db.add(their_ride)
    db.commit()
    try:
        seed_at(db, settings, NOW)

        assert db.scalars(select(Message).where(Message.booking_id == their_ride.id)).all() == []
    finally:
        db.delete(other)
        db.commit()


@pytest.mark.parametrize(
    "change",
    [
        {"email_provider": "resend"},
        {"sms_provider": "disabled"},
        {"payments_provider": "stripe"},
        {"maps_provider": "google"},
        {"env": "production"},
    ],
)
def test_the_flag_refuses_real_providers_and_production_before_writing(
    settings: Settings,
    db: Session,
    capsys: pytest.CaptureFixture[str],
    change: dict[str, str],
) -> None:
    real = settings.model_copy(update=change)

    assert main([*SEED, "--sample-data"], real) == 1

    assert "only runs with mock email, SMS, payments and maps" in capsys.readouterr().err
    assert db.scalars(select(Business).where(Business.slug == DEMO_SLUG)).first() is None
    assert (booking_count(db), driver_count(db)) == (0, 0)


def test_the_flag_allows_the_real_model(settings: Settings) -> None:
    # Real Claude calls cost money, but the person running the seed chose them.
    check_sample_data_settings(settings.model_copy(update={"llm_provider": "anthropic"}))


def test_a_failure_partway_says_the_data_is_incomplete_and_a_rerun_adds_nothing(
    settings: Settings,
    db: Session,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(self: object) -> None:
        raise RuntimeError("the inbox step broke")

    monkeypatch.setattr(sample_data._Sample, "inbox", broken)

    assert main([*SEED, "--sample-data"], settings) == 1
    err = capsys.readouterr().err
    assert "incomplete" in err
    assert "docs/testing-guide.md" in err
    assert "Resetting" in err
    # The drivers went in before the failure, so the guard sees them and adds nothing.
    assert (booking_count(db), driver_count(db)) == (0, 4)

    monkeypatch.undo()
    assert main([*SEED, "--sample-data"], settings) == 0
    assert "already has sample data" in capsys.readouterr().out
    assert (booking_count(db), driver_count(db)) == (0, 4)


def test_last_weeks_response_times_hold_when_seeded_early_on_a_monday(
    settings: Settings, db: Session
) -> None:
    monday_1am = datetime(2031, 6, 16, 5, 0, tzinfo=UTC)  # 01:00 in New York (daylight time)
    business = seed_at(db, settings, monday_1am)
    config = resolve_config(db, business, settings.verticals_dir)
    last_week = current_week(monday_1am, TIMEZONE) - timedelta(days=7)

    report = weekly_report(db, business, config, last_week)

    assert report.response_time.answered == 4
    assert report.response_time.unanswered == 0
    # (9 + 45 + 180 + 25) minutes / 4 = 64.75 minutes.
    assert report.response_time.average_seconds == 3885
