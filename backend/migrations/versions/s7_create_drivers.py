"""create drivers and point bookings.driver_id at them

Revision ID: s7_drivers
Revises: s6_phone_bookings
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s7_drivers"
down_revision: str | None = "s6_phone_bookings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "drivers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("phone", sa.String(length=40), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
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
            ["business_id"],
            ["businesses.id"],
            name=op.f("fk_drivers_business_id_businesses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_drivers")),
        sa.UniqueConstraint("id", "business_id", name=op.f("uq_drivers_id")),
    )
    op.create_index(op.f("ix_drivers_business_id"), "drivers", ["business_id"], unique=False)
    # S-3 left driver_id without a foreign key until this table existed.
    op.create_foreign_key(
        op.f("fk_bookings_driver_id_drivers"),
        "bookings",
        "drivers",
        ["driver_id", "business_id"],
        ["id", "business_id"],
    )
    op.create_index(
        "ix_bookings_driver_id_business_id", "bookings", ["driver_id", "business_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_bookings_driver_id_business_id", table_name="bookings")
    op.drop_constraint(op.f("fk_bookings_driver_id_drivers"), "bookings", type_="foreignkey")
    op.drop_index(op.f("ix_drivers_business_id"), table_name="drivers")
    op.drop_table("drivers")
