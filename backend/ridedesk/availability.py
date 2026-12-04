"""Whether the business is free for a ride, asked through the calendar adapter."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ridedesk.adapters.calendar import CalendarProvider
from ridedesk.models import Booking, Business

# How long a ride holds the calendar when nothing longer is known.
MINIMUM_RIDE = timedelta(hours=1)


def ride_window(
    pickup_at: datetime, route_minutes: int | None, hours: Decimal | None
) -> tuple[datetime, datetime]:
    """Pickup time to the longest of the route time, the booked hours and one hour.

    Worked out in UTC: adding hours to a local time adds wall-clock hours, which
    holds an hour too many or too few on the nights the clocks change.
    """
    start = pickup_at.astimezone(UTC)
    length = max(
        MINIMUM_RIDE,
        timedelta(minutes=route_minutes or 0),
        timedelta(hours=float(hours or 0)),
    )
    return start, start + length


def calendar_id(business_id: uuid.UUID) -> str:
    # Each business has its own calendar. Until a real calendar adapter needs a
    # stored id, the business id is the calendar id.
    return str(business_id)


def is_available(
    calendar: CalendarProvider, business_id: uuid.UUID, window: tuple[datetime, datetime]
) -> bool:
    start, end = window
    return calendar.is_free(calendar_id(business_id), start, end)


def hold_window(booking: Booking, window: tuple[datetime, datetime]) -> None:
    """Put the window just checked for availability on the booking.

    The database calendar reads `pickup_at` and `ride_ends_at` back as the
    booking's hold, so every write that creates or confirms a booking, or moves
    its pickup, sets both from the window it checked, through this function.
    """
    booking.pickup_at, booking.ride_ends_at = window


def lock_business(session: Session, business_id: uuid.UUID) -> None:
    """Hold the business row until commit, so its calendar checks and holds run one at a time.

    Two saves or approvals for overlapping times would otherwise both find the
    calendar free and both hold it. Other businesses are not affected.
    """
    session.execute(select(Business.id).where(Business.id == business_id).with_for_update())


def hold_and_commit(
    session: Session,
    calendar: CalendarProvider,
    booking: Booking,
    window: tuple[datetime, datetime],
) -> None:
    """Hold the window for a confirmed booking, on the booking and in the calendar, and commit.

    Used by every path that confirms a booking (a phone booking, an approval),
    so each holds its time the same way. A calendar that keeps no events of
    its own (the database calendar) returns "", and the booking row is the
    hold. If the commit fails, the calendar event is taken back.
    """
    hold_window(booking, window)
    session.flush()  # a new booking gets its id, for the event's title
    event_id = calendar.add_event(
        calendar_id(booking.business_id), *window, f"Booking {booking.id}"
    )
    booking.calendar_event_id = event_id or None
    try:
        session.commit()
    except Exception:
        if event_id:
            calendar.remove_event(calendar_id(booking.business_id), event_id)
        raise
