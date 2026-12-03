import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from ridedesk.adapters.calendar import MockCalendar
from ridedesk.availability import calendar_id, hold_window, is_available, ride_window
from ridedesk.models import Booking

PICKUP = datetime(2027, 1, 4, 15, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("route_minutes", "hours", "length"),
    [
        (None, None, timedelta(hours=1)),  # nothing known: one hour
        (20, None, timedelta(hours=1)),  # a short route still holds an hour
        (95, None, timedelta(minutes=95)),
        (30, Decimal("3.5"), timedelta(hours=3, minutes=30)),  # booked hours win
        (300, Decimal(2), timedelta(minutes=300)),  # a long route wins
    ],
)
def test_ride_window_takes_the_longest_known_length(
    route_minutes: int | None, hours: Decimal | None, length: timedelta
) -> None:
    assert ride_window(PICKUP, route_minutes, hours) == (PICKUP, PICKUP + length)


def test_a_ride_is_unavailable_when_it_overlaps_an_event() -> None:
    calendar = MockCalendar()
    business = uuid.uuid4()
    calendar.add_event(
        calendar_id(business), PICKUP + timedelta(minutes=30), PICKUP + timedelta(hours=2), "ride"
    )

    assert not is_available(calendar, business, ride_window(PICKUP, None, None))
    later = PICKUP + timedelta(hours=2)
    assert is_available(calendar, business, ride_window(later, None, None))


def test_each_business_has_its_own_calendar() -> None:
    calendar = MockCalendar()
    busy, other = uuid.uuid4(), uuid.uuid4()
    calendar.add_event(calendar_id(busy), PICKUP, PICKUP + timedelta(hours=1), "ride")

    assert not is_available(calendar, busy, ride_window(PICKUP, None, None))
    assert is_available(calendar, other, ride_window(PICKUP, None, None))


NY = ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    ("pickup_at", "hours"),
    [
        # Fall back: 02:00 EDT becomes 01:00 EST, so the wall clock repeats an hour.
        (datetime(2027, 11, 7, 0, 30, tzinfo=NY), Decimal(2)),
        # Spring forward: 02:00 EST becomes 03:00 EDT, so the wall clock skips an hour.
        (datetime(2027, 3, 14, 1, 30, tzinfo=NY), Decimal(2)),
    ],
)
def test_ride_window_holds_real_hours_across_dst(pickup_at: datetime, hours: Decimal) -> None:
    start, end = ride_window(pickup_at, None, hours)

    assert start == pickup_at  # the same instant
    assert start.utcoffset() == end.utcoffset() == timedelta(0)  # kept in UTC
    assert end - start == timedelta(hours=2)


def test_hold_window_puts_the_checked_window_on_the_booking() -> None:
    booking = Booking(pickup_at=PICKUP, ride_ends_at=PICKUP + timedelta(hours=1))
    later = PICKUP + timedelta(days=1)
    window = ride_window(later, 150, None)

    hold_window(booking, window)

    assert (booking.pickup_at, booking.ride_ends_at) == window
    assert booking.ride_ends_at - booking.pickup_at == timedelta(minutes=150)
