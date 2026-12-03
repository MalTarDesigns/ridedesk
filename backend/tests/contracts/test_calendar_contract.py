"""What every calendar must do, however it learns that a time is taken.

The mock is told with add_event. The database calendar reads confirmed
bookings, so there a hold is a confirmed booking, released by cancelling it.
Calendar ids are business ids.
"""

import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, update
from sqlalchemy.orm import Session

from ridedesk.adapters.calendar import CalendarProvider, DatabaseCalendar, MockCalendar
from ridedesk.models import Booking, BookingSource, BookingStatus, Business

NOON = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)

# Busy a calendar from start to end, and return a function that frees it again.
Hold = Callable[[str, datetime, datetime], Callable[[], None]]


def new_business(engine: Engine) -> str:
    with Session(engine) as session:
        business = Business(
            slug=f"cal-{uuid.uuid4().hex[:8]}", name="Cal", timezone="UTC", vertical="x"
        )
        session.add(business)
        session.commit()
        return str(business.id)


def confirmed_booking(engine: Engine) -> Hold:
    def hold(calendar_id: str, start: datetime, end: datetime) -> Callable[[], None]:
        with Session(engine) as session:
            booking = Booking(
                business_id=uuid.UUID(calendar_id),
                source=BookingSource.PHONE,
                status=BookingStatus.CONFIRMED,
                pickup_at=start,
                ride_ends_at=end,
                fields={},
                flags=[],
            )
            session.add(booking)
            session.commit()
            booking_id = booking.id

        def release() -> None:
            with Session(engine) as session:
                session.execute(
                    update(Booking)
                    .where(Booking.id == booking_id)
                    .values(status=BookingStatus.CANCELLED)
                )
                session.commit()

        return release

    return hold


def calendar_event(calendar: MockCalendar) -> Hold:
    def hold(calendar_id: str, start: datetime, end: datetime) -> Callable[[], None]:
        event_id = calendar.add_event(calendar_id, start, end, "Ride")
        return lambda: calendar.remove_event(calendar_id, event_id)

    return hold


@pytest.fixture
def setup(calendar: Any, database_url: str) -> Iterator[tuple[Hold, str, str]]:
    """The provider's hold, and two calendar ids."""
    if isinstance(calendar, MockCalendar):
        yield calendar_event(calendar), str(uuid.uuid4()), str(uuid.uuid4())
        return
    assert isinstance(calendar, DatabaseCalendar), "add a hold for this provider"
    engine = create_engine(database_url)
    try:
        yield confirmed_booking(engine), new_business(engine), new_business(engine)
    finally:
        engine.dispose()


def test_an_empty_calendar_is_free(
    calendar: CalendarProvider, setup: tuple[Hold, str, str]
) -> None:
    _, cal, _ = setup

    assert calendar.is_free(cal, NOON, NOON + HOUR)


def test_a_hold_blocks_overlapping_time_only(
    calendar: CalendarProvider, setup: tuple[Hold, str, str]
) -> None:
    hold, cal, _ = setup
    hold(cal, NOON, NOON + HOUR)

    assert not calendar.is_free(cal, NOON + HOUR / 2, NOON + 2 * HOUR)
    assert not calendar.is_free(cal, NOON - HOUR, NOON + 2 * HOUR)  # covers it whole
    assert calendar.is_free(cal, NOON + HOUR, NOON + 2 * HOUR)  # back to back is fine
    assert calendar.is_free(cal, NOON - HOUR, NOON)


def test_one_calendar_does_not_block_another(
    calendar: CalendarProvider, setup: tuple[Hold, str, str]
) -> None:
    hold, cal, other = setup
    hold(cal, NOON, NOON + HOUR)

    assert calendar.is_free(other, NOON, NOON + HOUR)


def test_releasing_a_hold_frees_its_time(
    calendar: CalendarProvider, setup: tuple[Hold, str, str]
) -> None:
    hold, cal, _ = setup
    release = hold(cal, NOON, NOON + HOUR)
    release()

    assert calendar.is_free(cal, NOON, NOON + HOUR)


def test_a_window_that_ends_before_it_starts_is_rejected(
    calendar: CalendarProvider, setup: tuple[Hold, str, str]
) -> None:
    _, cal, _ = setup

    with pytest.raises(ValueError):
        calendar.is_free(cal, NOON, NOON - HOUR)
