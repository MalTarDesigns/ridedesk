"""Which rides still need a driver soon enough to warn the owner."""

from datetime import UTC, datetime, timedelta

from ridedesk.models import Booking, BookingStatus

# The rides that will run. Declined and cancelled ones never need a driver.
LIVE: frozenset[BookingStatus] = frozenset({BookingStatus.REQUESTED, BookingStatus.CONFIRMED})


def needs_driver(
    booking: Booking, warning_hours: int, now: datetime, driver_active: bool = True
) -> bool:
    """True for a live ride with no driver whose pickup is in (now, now + warning_hours].

    A ride whose driver has been deactivated counts as having none: he will not drive it.

    The window is elapsed time, so across a daylight saving change 24 hours is
    24 real hours, not the same clock time tomorrow.
    """
    # In UTC, because Python adds and compares two times in the same zone by
    # their wall clocks, which would make the window 23 or 25 hours long.
    pickup_at, now = booking.pickup_at.astimezone(UTC), now.astimezone(UTC)
    return (
        (booking.driver_id is None or not driver_active)
        and booking.status in LIVE
        and now < pickup_at <= now + timedelta(hours=warning_hours)
    )
