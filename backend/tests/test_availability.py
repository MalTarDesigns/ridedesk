import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from ridedesk.adapters.calendar import MockCalendar
from ridedesk.availability import calendar_id, is_available, ride_window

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
