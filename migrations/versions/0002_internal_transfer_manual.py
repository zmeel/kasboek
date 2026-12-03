"""Remember when the user set the internal transfer flag by hand.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add transactions.is_internal_transfer_manual."""
    with op.batch_alter_table("transactions") as batch:
        batch.add_column(
            sa.Column(
                "is_internal_transfer_manual",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )


def downgrade() -> None:
    """Remove transactions.is_internal_transfer_manual."""
    with op.batch_alter_table("transactions") as batch:
        batch.drop_column("is_internal_transfer_manual")
