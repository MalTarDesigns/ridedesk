"""add the owner's price and confirmation choice to bookings

Revision ID: s6_phone_bookings
Revises: s11_messages
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s6_phone_bookings"
down_revision: str | None = "s11_messages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("bookings", sa.Column("owner_price", sa.Numeric(10, 2), nullable=True))
    op.add_column(
        "bookings",
        sa.Column("send_confirmation", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("bookings", "send_confirmation")
    op.drop_column("bookings", "owner_price")
