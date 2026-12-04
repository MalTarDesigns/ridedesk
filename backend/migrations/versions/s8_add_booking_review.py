"""add the AI suggestion and the calendar event to bookings

Revision ID: s8_review
Revises: s7_drivers
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "s8_review"
down_revision: str | None = "s7_drivers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("bookings", sa.Column("ai_suggestion", postgresql.JSONB(astext_type=sa.Text())))
    op.add_column("bookings", sa.Column("calendar_event_id", sa.String(length=255)))


def downgrade() -> None:
    op.drop_column("bookings", "calendar_event_id")
    op.drop_column("bookings", "ai_suggestion")
