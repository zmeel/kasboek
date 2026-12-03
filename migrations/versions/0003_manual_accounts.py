"""Mark accounts the user added by hand (without an import).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add accounts.is_manual (native ADD COLUMN, no rebuild)."""
    op.add_column(
        "accounts",
        sa.Column("is_manual", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    """Remove accounts.is_manual."""
    with op.batch_alter_table("accounts") as batch:
        batch.drop_column("is_manual")
