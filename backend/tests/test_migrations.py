import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from ridedesk.db import Base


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
    # composite index serves both instead of two single-column ones.
    engine = create_engine(database_url)
    try:
        indexes = inspect(engine).get_indexes("bookings")
    finally:
        engine.dispose()

    assert [(index["name"], index["column_names"]) for index in indexes] == [
        ("ix_bookings_business_id_pickup_at", ["business_id", "pickup_at"])
    ]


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
