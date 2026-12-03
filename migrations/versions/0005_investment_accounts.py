"""Investment accounts: internal transfers flagged by the importer, an extra account number
and valuations of the investments.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Two native ADD COLUMNs and a new table (no rebuild of existing tables)."""
    op.add_column(
        "transactions",
        sa.Column("is_internal_by_import", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("accounts", sa.Column("alias_number", sa.Text(), nullable=True))
    create_valuations_table()


def create_valuations_table() -> None:
    """Value of the investments (positions, without cash) of an account on a date."""
    op.create_table(
        "account_valuations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("valuation_date", sa.Date(), nullable=False),
        sa.Column("positions_value_cents", sa.Integer(), nullable=False),
        sa.Column("reported_cash_cents", sa.Integer(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        *valuation_constraints(),
    )


def valuation_constraints() -> list[sa.Constraint]:
    """Primary key, foreign key, allowed sources and one valuation per account per date."""
    return [
        sa.CheckConstraint(
            "source IN ('portfolio', 'manual')", name=op.f("ck_account_valuations_valid_source")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_account_valuations_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_valuations")),
        sa.UniqueConstraint(
            "account_id",
            "valuation_date",
            name=op.f("uq_account_valuations_account_id_valuation_date"),
        ),
    ]


def downgrade() -> None:
    """Drop the valuations and both columns."""
    op.drop_table("account_valuations")
    with op.batch_alter_table("accounts") as batch:
        batch.drop_column("alias_number")
    with op.batch_alter_table("transactions") as batch:
        batch.drop_column("is_internal_by_import")
