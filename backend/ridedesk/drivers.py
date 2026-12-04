"""Putting drivers on rides, and which rides still need one soon enough to warn the owner."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from ridedesk.models import Booking, BookingStatus, Driver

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


class NotAnActiveDriverError(ValueError):
    """The driver is not one of the booking's business's active drivers."""


def set_driver(session: Session, booking: Booking, driver_id: uuid.UUID | None) -> None:
    """Put a driver on a ride, change him, or take him off with None, then commit.

    Raises NotAnActiveDriverError, before anything changes, for an unknown
    driver id, a driver of another business, or one who has been deactivated.
    """
    if driver_id is not None:
        # Locked until the commit, so a deactivation saved at the same moment
        # cannot slip in between this check and the assignment.
        driver = session.get(Driver, driver_id, with_for_update=True)
        if driver is None or driver.business_id != booking.business_id or not driver.active:
            raise NotAnActiveDriverError
    booking.driver_id = driver_id
    session.commit()
