"""create payment_links

Revision ID: s13_payment_links
Revises: s12_payments
Create Date: 2026-12-03

Named for its story rather than numbered, because S-13 was built beside other
stories. When the branches are combined, down_revision is re-pointed at the
head it then follows.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s13_payment_links"
down_revision: str | None = "s12_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "payment_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("booking_id", sa.Uuid(), nullable=False),
        sa.Column("method", sa.String(length=64), nullable=False),
        sa.Column("provider_reference", sa.String(length=255), nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("provider_payment_id", sa.String(length=255), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["booking_id"],
            ["bookings.id"],
            name=op.f("fk_payment_links_booking_id_bookings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            name=op.f("fk_payment_links_business_id_businesses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_links")),
        sa.UniqueConstraint("provider_reference", name=op.f("uq_payment_links_provider_reference")),
    )
    op.create_index(
        op.f("ix_payment_links_business_id_booking_id"),
        "payment_links",
        ["business_id", "booking_id"],
    )
    op.create_index(
        op.f("ix_payment_links_provider_payment_id"), "payment_links", ["provider_payment_id"]
    )


def downgrade() -> None:
    op.drop_table("payment_links")
