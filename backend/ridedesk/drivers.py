"""Which rides still need a driver soon enough to warn the owner."""

from datetime import UTC, datetime, timedelta

from ridedesk.models import Booking, BookingStatus

# Declined and cancelled rides will not run, so they never need a driver.
_LIVE = {BookingStatus.REQUESTED, BookingStatus.CONFIRMED}


def needs_driver(booking: Booking, warning_hours: int, now: datetime) -> bool:
    """True for a live ride with no driver whose pickup is in (now, now + warning_hours].

    The window is elapsed time, so across a daylight saving change 24 hours is
    24 real hours, not the same clock time tomorrow.
    """
    # In UTC, because Python adds and compares two times in the same zone by
    # their wall clocks, which would make the window 23 or 25 hours long.
    pickup_at, now = booking.pickup_at.astimezone(UTC), now.astimezone(UTC)
    return (
        booking.driver_id is None
        and booking.status in _LIVE
        and now < pickup_at <= now + timedelta(hours=warning_hours)
    )
