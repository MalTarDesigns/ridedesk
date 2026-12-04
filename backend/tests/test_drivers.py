"""The no-driver warning window. Times are written in the business's timezone."""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ridedesk.drivers import needs_driver
from ridedesk.models import Booking, BookingStatus

NY = ZoneInfo("America/New_York")
NOW = datetime(2027, 1, 4, 9, 0, tzinfo=NY)
WINDOW = 24


def booking(
    pickup_at: datetime,
    status: BookingStatus = BookingStatus.CONFIRMED,
    driver_id: uuid.UUID | None = None,
) -> Booking:
    return Booking(pickup_at=pickup_at, status=status, driver_id=driver_id)


@pytest.mark.parametrize(
    ("pickup_at", "warned"),
    [
        (NOW - timedelta(minutes=1), False),  # already gone
        (NOW, False),  # leaving now: too late to warn about
        (NOW + timedelta(minutes=1), True),
        (datetime(2027, 1, 5, 9, 0, tzinfo=NY), True),  # exactly 24 hours: inside
        (datetime(2027, 1, 5, 9, 1, tzinfo=NY), False),  # a minute past the window
    ],
)
def test_the_window_runs_from_now_to_the_configured_hours(
    pickup_at: datetime, warned: bool
) -> None:
    assert needs_driver(booking(pickup_at), WINDOW, NOW) is warned


def test_the_window_is_elapsed_time_across_a_clock_change() -> None:
    # Clocks go back at 02:00 on Sunday 1 November 2026 in New York, so noon on
    # Sunday is 25 hours after noon on Saturday and falls outside a 24 hour window.
    saturday_noon = datetime(2026, 10, 31, 12, 0, tzinfo=NY)

    assert needs_driver(booking(datetime(2026, 11, 1, 11, 0, tzinfo=NY)), 24, saturday_noon)
    assert not needs_driver(booking(datetime(2026, 11, 1, 12, 0, tzinfo=NY)), 24, saturday_noon)


def test_the_window_comes_from_the_config() -> None:
    in_30_hours = booking(NOW + timedelta(hours=30))

    assert not needs_driver(in_30_hours, 24, NOW)
    assert needs_driver(in_30_hours, 48, NOW)


def test_a_ride_with_a_driver_needs_no_warning() -> None:
    assert not needs_driver(booking(NOW + timedelta(hours=2), driver_id=uuid.uuid4()), WINDOW, NOW)


@pytest.mark.parametrize(
    ("status", "warned"),
    [
        (BookingStatus.REQUESTED, True),
        (BookingStatus.CONFIRMED, True),
        (BookingStatus.DECLINED, False),
        (BookingStatus.CANCELLED, False),
    ],
)
def test_only_live_bookings_are_warned_about(status: BookingStatus, warned: bool) -> None:
    assert needs_driver(booking(NOW + timedelta(hours=2), status), WINDOW, NOW) is warned


def test_a_ride_whose_driver_was_deactivated_needs_a_new_one() -> None:
    ride = booking(NOW + timedelta(hours=2), driver_id=uuid.uuid4())

    assert needs_driver(ride, WINDOW, NOW, driver_active=False)
    assert not needs_driver(ride, WINDOW, NOW, driver_active=True)
