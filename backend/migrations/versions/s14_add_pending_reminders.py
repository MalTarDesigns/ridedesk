"""pending reminders: two message statuses, one reminder per booking, links by message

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
    # Which message carried each payment link, so one message's links can be
    # turned off alone (a skipped or re-written reminder).
    op.add_column("payment_links", sa.Column("message_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_payment_links_message_id_messages"),
        "payment_links",
        "messages",
        ["message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_payment_links_message_id"), "payment_links", ["message_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_payment_links_message_id"), table_name="payment_links")
    op.drop_constraint(
        op.f("fk_payment_links_message_id_messages"), "payment_links", type_="foreignkey"
    )
    op.drop_column("payment_links", "message_id")
    op.drop_index("uq_messages_one_reminder_per_booking", table_name="messages")
    # Reminders that never went out have no place in the older schema.
    op.execute("DELETE FROM messages WHERE status IN ('pending', 'skipped')")
    op.drop_constraint(op.f("ck_messages_status_known"), "messages", type_="check")
    op.create_check_constraint(
        op.f("ck_messages_status_known"), "messages", "status IN ('sent', 'failed')"
    )
