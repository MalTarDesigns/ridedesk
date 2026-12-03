"""add bookings.ride_ends_at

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


def downgrade() -> None:
    op.drop_column("bookings", "ride_ends_at")
