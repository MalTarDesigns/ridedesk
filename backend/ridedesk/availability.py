"""Whether the business is free for a ride, asked through the calendar adapter."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from ridedesk.adapters.calendar import CalendarProvider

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
