import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from ridedesk.adapters.calendar import DatabaseCalendar
from ridedesk.main import create_app
from ridedesk.models import HOLDS_CALENDAR, Booking, BookingSource, BookingStatus, Business
from tests.factories import suite_settings

NOON = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


@pytest.fixture
def engine(database_url: str) -> Iterator[Engine]:
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


def business_with_booking(engine: Engine, status: BookingStatus) -> str:
    with Session(engine) as session:
        business = Business(
            slug=f"cal-{uuid.uuid4().hex[:8]}", name="Cal", timezone="UTC", vertical="x"
        )
        session.add(business)
        session.flush()
        session.add(
            Booking(
                business_id=business.id,
                source=BookingSource.ONLINE,
                status=status,
                pickup_at=NOON,
                ride_ends_at=NOON + HOUR,
                fields={},
                flags=[],
            )
        )
        session.commit()
        return str(business.id)


@pytest.mark.parametrize("status", list(BookingStatus))
def test_a_booking_holds_its_time_only_in_a_holding_status(
    engine: Engine, status: BookingStatus
) -> None:
    calendar = DatabaseCalendar(engine)
    business = business_with_booking(engine, status)

    free = calendar.is_free(business, NOON, NOON + HOUR)

    assert free == (status not in HOLDS_CALENDAR)


def test_events_are_not_stored_because_the_booking_is_the_hold(engine: Engine) -> None:
    calendar = DatabaseCalendar(engine)
    business = business_with_booking(engine, BookingStatus.REQUESTED)

    event_id = calendar.add_event(business, NOON, NOON + HOUR, "Ride")
    calendar.remove_event(business, event_id)

    assert event_id == ""
    assert calendar.is_free(business, NOON, NOON + HOUR)


def test_the_registry_gives_it_a_small_pool_the_app_closes(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(suite_settings(database_url=database_url, calendar_provider="database"))
    calendar = app.state.adapters.calendar
    assert isinstance(calendar, DatabaseCalendar)
    pool = calendar.engine.pool
    assert isinstance(pool, QueuePool)
    assert pool.size() == 2
    closed: list[bool] = []
    monkeypatch.setattr(calendar, "close", lambda: closed.append(True))

    with TestClient(app):
        assert closed == []

    assert closed == [True]  # on shutdown
