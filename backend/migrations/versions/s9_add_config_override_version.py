"""add a version to business config overrides

Revision ID: s9_config_override_version
Revises: s8_review
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "s9_config_override_version"
down_revision: str | None = "s8_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing rows start at version 1, the same as a first save.
    op.add_column(
        "business_config_overrides",
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("business_config_overrides", "version")
