"""add bookings.ride_ends_at and an index over calendar holds

Revision ID: real_adapters_ride_ends_at
Revises: 0005
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "real_adapters_ride_ends_at"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("bookings", sa.Column("ride_ends_at", sa.DateTime(timezone=True), nullable=True))
    # Existing bookings get the shortest ride window, one hour (S-3's minimum).
    op.execute("UPDATE bookings SET ride_ends_at = pickup_at + interval '1 hour'")
    op.alter_column("bookings", "ride_ends_at", nullable=False)
    # For the database calendar's availability check. The statuses must match
    # HOLDS_CALENDAR in ridedesk/models/booking.py; a test checks that they do.
    op.create_index(
        "ix_bookings_calendar_holds",
        "bookings",
        ["business_id", "ride_ends_at"],
        postgresql_where=sa.text("status IN ('confirmed')"),
    )


def downgrade() -> None:
    op.drop_index("ix_bookings_calendar_holds", table_name="bookings")
    op.drop_column("bookings", "ride_ends_at")
