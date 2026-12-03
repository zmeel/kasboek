"""Transactions that do not come from an import: mirrors and manual bookings.

A mirror is the counter-booking of a transfer on an own account that cannot be imported
(for example savings at another bank). A manual booking is entered by the user, such as
interest. Both need an import batch to be optional, so the table is rebuilt.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORIGIN_CHECK = "valid_origin"  # the naming convention adds "ck_transactions_"
MIRROR_FOREIGN_KEY = "fk_transactions_mirror_of_id_transactions"
MIRROR_INDEX = "ix_transactions_mirror_of_id"


def upgrade() -> None:
    """Optional import batch, plus origin and mirror_of_id (table rebuild, foreign keys off)."""
    with op.batch_alter_table("transactions", recreate="always") as batch:
        batch.alter_column("import_batch_id", existing_type=sa.Integer(), nullable=True)
        batch.add_column(sa.Column("origin", sa.Text(), server_default="import", nullable=False))
        batch.add_column(sa.Column("mirror_of_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            MIRROR_FOREIGN_KEY, "transactions", ["mirror_of_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_check_constraint(ORIGIN_CHECK, "origin IN ('import', 'mirror', 'manual')")
        batch.create_index(MIRROR_INDEX, ["mirror_of_id"])


def downgrade() -> None:
    """Remove mirrors and manual bookings, then the columns; the import batch is required again."""
    op.execute("DELETE FROM transactions WHERE origin != 'import'")
    with op.batch_alter_table("transactions", recreate="always") as batch:
        batch.drop_index(MIRROR_INDEX)
        batch.drop_constraint(op.f("ck_transactions_valid_origin"), type_="check")
        batch.drop_constraint(MIRROR_FOREIGN_KEY, type_="foreignkey")
        batch.drop_column("mirror_of_id")
        batch.drop_column("origin")
        batch.alter_column("import_batch_id", existing_type=sa.Integer(), nullable=False)
