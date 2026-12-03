from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from ridedesk.db import Base
from ridedesk.models import HOLDS_CALENDAR, BookingStatus


def test_migrations_create_businesses(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        columns = {c["name"] for c in inspect(engine).get_columns("businesses")}
    finally:
        engine.dispose()

    assert columns == {"id", "slug", "name", "timezone", "vertical", "created_at", "updated_at"}


def test_models_match_migrations(database_url: str) -> None:
    # Fails when a model changes without a matching Alembic revision.
    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    finally:
        engine.dispose()

    assert diff == []


def test_bookings_have_one_index_for_a_business_calendar(database_url: str) -> None:
    # Bookings are always read per business and by pickup time, so one
    # composite index serves both instead of two single-column ones. The
    # availability check has its own small index over the bookings that hold
    # the calendar.
    engine = create_engine(database_url)
    try:
        indexes = inspect(engine).get_indexes("bookings")
    finally:
        engine.dispose()

    assert sorted((index["name"], index["column_names"]) for index in indexes) == [
        ("ix_bookings_business_id_pickup_at", ["business_id", "pickup_at"]),
        ("ix_bookings_calendar_holds", ["business_id", "ride_ends_at"]),
        # Backs the driver foreign key: deactivating a driver counts his rides.
        ("ix_bookings_driver_id_business_id", ["driver_id", "business_id"]),
    ]


def test_the_calendar_holds_index_covers_exactly_the_holding_statuses(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            definition = conn.execute(
                text(
                    "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_bookings_calendar_holds'"
                )
            ).scalar_one()
    finally:
        engine.dispose()

    where = definition.split(" WHERE ", 1)[1]
    assert {status.value for status in BookingStatus if f"'{status.value}'" in where} == {
        status.value for status in HOLDS_CALENDAR
    }


@pytest.mark.parametrize(("column", "value"), [("source", "email"), ("status", "pending")])
def test_bookings_only_store_known_sources_and_statuses(
    database_url: str, column: str, value: str
) -> None:
    engine = create_engine(database_url)
    values = {"source": "online", "status": "requested", column: value}
    try:
        with engine.connect() as conn, pytest.raises(IntegrityError, match=f"{column}_known"):
            business = conn.execute(
                text(
                    "INSERT INTO businesses (id, slug, name, timezone, vertical) VALUES "
                    "(gen_random_uuid(), 'ck-' || gen_random_uuid(), 'X', 'UTC', 'x') "
                    "RETURNING id"
                )
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO bookings"
                    " (id, business_id, source, status, pickup_at, ride_ends_at, fields, flags)"
                    " VALUES (gen_random_uuid(), :business, :source, :status, now(),"
                    " now() + interval '1 hour', '{}', '[]')"
                ),
                {"business": business, **values},
            )
    finally:
        engine.dispose()


def test_messages_have_a_booking_index_and_one_reminder_per_booking(database_url: str) -> None:
    # booking_id leads, so deleting a booking finds its messages by index for the
    # cascade, and every read is still scoped to the business. The partial unique
    # index allows one reminder per booking (S-14).
    engine = create_engine(database_url)
    try:
        indexes = inspect(engine).get_indexes("messages")
    finally:
        engine.dispose()

    assert sorted(
        (index["name"], index["column_names"], bool(index["unique"])) for index in indexes
    ) == [
        ("ix_messages_booking_id_business_id", ["booking_id", "business_id"], False),
        ("uq_messages_one_reminder_per_booking", ["booking_id"], True),
    ]


@pytest.mark.parametrize(
    ("column", "value"),
    [("channel", "fax"), ("recipient_kind", "owner"), ("status", "queued")],
)
def test_messages_only_store_known_channels_kinds_and_statuses(
    database_url: str, column: str, value: str
) -> None:
    engine = create_engine(database_url)
    values = {"channel": "email", "recipient_kind": "customer", "status": "sent", column: value}
    try:
        with engine.connect() as conn, pytest.raises(IntegrityError, match=f"{column}_known"):
            business = conn.execute(
                text(
                    "INSERT INTO businesses (id, slug, name, timezone, vertical) VALUES "
                    "(gen_random_uuid(), 'ck-' || gen_random_uuid(), 'X', 'UTC', 'x') "
                    "RETURNING id"
                )
            ).scalar_one()
            booking = conn.execute(
                text(
                    "INSERT INTO bookings"
                    " (id, business_id, source, status, pickup_at, ride_ends_at, fields, flags)"
                    " VALUES (gen_random_uuid(), :business, 'online', 'requested', now(),"
                    " now() + interval '1 hour', '{}', '[]')"
                    " RETURNING id"
                ),
                {"business": business},
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO messages (id, business_id, booking_id, channel, recipient,"
                    " recipient_kind, type, body, status) VALUES (gen_random_uuid(), :business,"
                    " :booking, :channel, 'a@b.c', :recipient_kind, 'confirmation', 'x', :status)"
                ),
                {"business": business, "booking": booking, **values},
            )
    finally:
        engine.dispose()


def test_a_booking_cannot_point_at_another_businesss_driver(database_url: str) -> None:
    engine = create_engine(database_url)
    new_business = (
        "INSERT INTO businesses (id, slug, name, timezone, vertical) VALUES "
        "(gen_random_uuid(), 'fk-' || gen_random_uuid(), 'X', 'UTC', 'x') RETURNING id"
    )
    try:
        with engine.connect() as conn:
            ours = conn.execute(text(new_business)).scalar_one()
            theirs = conn.execute(text(new_business)).scalar_one()
            their_driver = conn.execute(
                text(
                    "INSERT INTO drivers (id, business_id, name, phone) VALUES"
                    " (gen_random_uuid(), :business, 'Sam', '+1 555 0101') RETURNING id"
                ),
                {"business": theirs},
            ).scalar_one()
            with pytest.raises(IntegrityError, match="fk_bookings_driver_id_drivers"):
                conn.execute(
                    text(
                        "INSERT INTO bookings (id, business_id, source, status, pickup_at,"
                        " ride_ends_at, fields, flags, driver_id) VALUES (gen_random_uuid(),"
                        " :business, 'online', 'requested', now(), now() + interval '1 hour',"
                        " '{}', '[]', :driver)"
                    ),
                    {"business": ours, "driver": their_driver},
                )
    finally:
        engine.dispose()


def _insert_message(conn: Connection, business: Any, booking: Any, kind: str) -> None:
    conn.execute(
        text(
            "INSERT INTO messages (id, business_id, booking_id, channel, recipient,"
            " recipient_kind, type, body, status) VALUES (gen_random_uuid(), :business,"
            " :booking, 'email', 'a@b.c', 'customer', :kind, 'x', 'pending')"
        ),
        {"business": business, "booking": booking, "kind": kind},
    )


def test_the_database_refuses_a_second_reminder_for_a_booking(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            business = conn.execute(
                text(
                    "INSERT INTO businesses (id, slug, name, timezone, vertical) VALUES "
                    "(gen_random_uuid(), 'uq-' || gen_random_uuid(), 'X', 'UTC', 'x') "
                    "RETURNING id"
                )
            ).scalar_one()
            booking = conn.execute(
                text(
                    "INSERT INTO bookings"
                    " (id, business_id, source, status, pickup_at, ride_ends_at, fields, flags)"
                    " VALUES (gen_random_uuid(), :business, 'online', 'confirmed', now(),"
                    " now() + interval '1 hour', '{}', '[]')"
                    " RETURNING id"
                ),
                {"business": business},
            ).scalar_one()
            # Other message types may repeat; only the reminder is unique.
            _insert_message(conn, business, booking, "confirmation")
            _insert_message(conn, business, booking, "confirmation")
            _insert_message(conn, business, booking, "reminder")
            with pytest.raises(IntegrityError, match="uq_messages_one_reminder_per_booking"):
                _insert_message(conn, business, booking, "reminder")
    finally:
        engine.dispose()
