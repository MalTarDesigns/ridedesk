"""create payments

Revision ID: s12_payments
Revises: s9_config_override_version
Create Date: 2026-12-03

Named for its story rather than numbered, because S-12 was built beside other
stories. When the branches are combined, down_revision is re-pointed at the
head it then follows.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s12_payments"
down_revision: str | None = "s9_config_override_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("method", sa.String(length=64), nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payments_amount_positive")),
        sa.CheckConstraint("kind IN ('payment', 'refund')", name=op.f("ck_payments_kind_known")),
        sa.ForeignKeyConstraint(
            ["booking_id"],
            ["bookings.id"],
            name=op.f("fk_payments_booking_id_bookings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            name=op.f("fk_payments_business_id_businesses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint("business_id", "idempotency_key", name=op.f("uq_payments_business_id")),
    )
    op.create_index(
        op.f("ix_payments_business_id_booking_id"), "payments", ["business_id", "booking_id"]
    )


def downgrade() -> None:
    op.drop_table("payments")
