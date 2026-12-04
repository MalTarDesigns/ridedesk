import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy import Engine, exists, select
from sqlalchemy.orm import Session

from ridedesk.models.booking import HOLDS_CALENDAR, Booking


class CalendarProvider(Protocol):
    """Availability per calendar. Each business has its own calendar id.

    A confirmed booking holds its time. A provider may read that from the
    booking itself, as the database calendar does: its `add_event` stores
    nothing and returns "", so it cannot block time that has no booking (an
    owner's day off, say). An external calendar stores real events instead.
    Callers add an event when a booking is confirmed and remove it when the
    booking is released, which suits both kinds.
    """

    def is_free(self, calendar_id: str, start: datetime, end: datetime) -> bool:
        """True when nothing overlaps [start, end). Raises ValueError if end <= start."""
        ...

    def add_event(self, calendar_id: str, start: datetime, end: datetime, title: str) -> str:
        """Hold the time for a confirmed booking and return the event id.

        The id is "" when the provider keeps no events of its own.
        """
        ...

    def remove_event(self, calendar_id: str, event_id: str) -> None: ...


@dataclass(frozen=True)
class _Event:
    start: datetime
    end: datetime
    title: str


def _check_window(start: datetime, end: datetime) -> None:
    if end <= start:
        raise ValueError("end must be after start")


class MockCalendar:
    """In-memory calendars, kept apart by calendar id."""

    def __init__(self) -> None:
        self.calendars: defaultdict[str, dict[str, _Event]] = defaultdict(dict)

    def is_free(self, calendar_id: str, start: datetime, end: datetime) -> bool:
        _check_window(start, end)
        events = self.calendars[calendar_id].values()
        return all(e.end <= start or e.start >= end for e in events)

    def add_event(self, calendar_id: str, start: datetime, end: datetime, title: str) -> str:
        _check_window(start, end)
        event_id = uuid.uuid4().hex
        self.calendars[calendar_id][event_id] = _Event(start, end, title)
        return event_id

    def remove_event(self, calendar_id: str, event_id: str) -> None:
        self.calendars[calendar_id].pop(event_id, None)


class DatabaseCalendar:
    """Availability from the bookings table: no external calendar needed.

    The calendar id is the business id. A time is taken when one of the
    business's bookings in a holding status (HOLDS_CALENDAR) overlaps it, so
    confirming, declining or cancelling a booking is what holds or frees time.

    Each check runs in its own short session, so it sees committed bookings
    only, never the caller's uncommitted changes. Two confirmations racing for
    the same time need a lock around check and commit (planned for S-8).
    """

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def close(self) -> None:
        self.engine.dispose()

    def is_free(self, calendar_id: str, start: datetime, end: datetime) -> bool:
        _check_window(start, end)
        overlapping = exists().where(
            Booking.business_id == uuid.UUID(calendar_id),
            Booking.status.in_(HOLDS_CALENDAR),
            Booking.pickup_at < end,
            Booking.ride_ends_at > start,
        )
        with Session(self.engine) as session:
            return not session.scalar(select(overlapping))

    def add_event(self, calendar_id: str, start: datetime, end: datetime, title: str) -> str:
        """Nothing to store: a booking's status already holds its time. Returns ""."""
        _check_window(start, end)
        return ""

    def remove_event(self, calendar_id: str, event_id: str) -> None:
        """Nothing to remove: declining or cancelling the booking frees its time."""
