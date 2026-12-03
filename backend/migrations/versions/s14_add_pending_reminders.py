"""pending reminders: two message statuses and one reminder per booking

Revision ID: s14_reminders
Revises: s13_payment_links
Create Date: 2026-12-03

Named for its story rather than numbered, because S-14 was built beside other
stories. When the branches are combined, down_revision is re-pointed at the
head it then follows.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s14_reminders"
down_revision: str | None = "s13_payment_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_messages_status_known"), "messages", type_="check")
    op.create_check_constraint(
        op.f("ck_messages_status_known"),
        "messages",
        "status IN ('pending', 'sent', 'failed', 'skipped')",
    )
    op.create_index(
        "uq_messages_one_reminder_per_booking",
        "messages",
        ["booking_id"],
        unique=True,
        postgresql_where=sa.text("type = 'reminder'"),
    )


def downgrade() -> None:
    op.drop_index("uq_messages_one_reminder_per_booking", table_name="messages")
    # Reminders that never went out have no place in the older schema.
    op.execute("DELETE FROM messages WHERE status IN ('pending', 'skipped')")
    op.drop_constraint(op.f("ck_messages_status_known"), "messages", type_="check")
    op.create_check_constraint(
        op.f("ck_messages_status_known"), "messages", "status IN ('sent', 'failed')"
    )
