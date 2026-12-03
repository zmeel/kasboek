"""Initial schema: accounts, import batches, transactions, labels and label rules.

Revision ID: 0001
Revises:
Create Date: 2026-12-03
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create all tables and indexes."""
    create_accounts()
    create_import_batches()
    create_labels()
    create_label_rules()
    create_transactions()
    create_transaction_labels()


def downgrade() -> None:
    """Drop all tables; indexes are dropped together with their table."""
    for table in (
        "transaction_labels",
        "transactions",
        "label_rules",
        "labels",
        "import_batches",
        "accounts",
    ):
        op.drop_table(table)


def created_at_column() -> sa.Column[datetime]:
    """The created_at column every table has (naive UTC)."""
    return sa.Column("created_at", sa.DateTime(), nullable=False)


def foreign_key_column(
    table: str, column: str, target: str, ondelete: str, *, nullable: bool = False
) -> sa.Column[int]:
    """Integer column referencing ``<target>.id``, named like the models' naming convention."""
    foreign_key = sa.ForeignKey(
        f"{target}.id", name=f"fk_{table}_{column}_{target}", ondelete=ondelete
    )
    return sa.Column(column, sa.Integer(), foreign_key, nullable=nullable)


def create_accounts() -> None:
    """Own (and possibly foreign) bank accounts."""
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("institution", sa.Text(), nullable=False),
        sa.Column("account_number", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("account_type", sa.Text(), nullable=False),
        sa.Column("currency", sa.String(3), server_default="EUR", nullable=False),
        sa.Column("is_own", sa.Boolean(), server_default=sa.true(), nullable=False),
        created_at_column(),
        sa.UniqueConstraint(
            "institution", "account_number", name="uq_accounts_institution_account_number"
        ),
    )


def create_import_batches() -> None:
    """One row per imported file."""
    op.create_table(
        "import_batches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("file_sha256", sa.String(64), nullable=False),
        sa.Column("importer_name", sa.Text(), nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=False),
        sa.Column("rows_imported", sa.Integer(), nullable=False),
        sa.Column("rows_duplicate", sa.Integer(), nullable=False),
        sa.Column("rows_failed", sa.Integer(), nullable=False),
        sa.Column("imported_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("file_sha256", name="uq_import_batches_file_sha256"),
    )


def create_labels() -> None:
    """User defined labels, optionally nested via parent_id."""
    op.create_table(
        "labels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(collation="NOCASE"), nullable=False),
        sa.Column("color", sa.String(7), server_default="#888888", nullable=False),
        foreign_key_column("labels", "parent_id", "labels", "SET NULL", nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        created_at_column(),
        sa.UniqueConstraint("name", name="uq_labels_name"),
    )
    op.create_index("ix_labels_parent_id", "labels", ["parent_id"])


def create_label_rules() -> None:
    """Saved searches that automatically assign a label."""
    op.create_table(
        "label_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        foreign_key_column("label_rules", "label_id", "labels", "CASCADE"),
        sa.Column("filter_json", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        created_at_column(),
    )
    op.create_index("ix_label_rules_label_id", "label_rules", ["label_id"])


def create_transactions() -> None:
    """Booked transactions, deduplicated per account via their fingerprint."""
    op.create_table(
        "transactions",
        *transaction_key_columns(),
        *transaction_detail_columns(),
        sa.UniqueConstraint(
            "account_id", "fingerprint", name="uq_transactions_account_id_fingerprint"
        ),
    )
    create_transaction_indexes()


def transaction_key_columns() -> list[sa.Column[int]]:
    """Primary key and foreign keys of a transaction."""
    return [
        sa.Column("id", sa.Integer(), primary_key=True),
        foreign_key_column("transactions", "account_id", "accounts", "RESTRICT"),
        foreign_key_column("transactions", "import_batch_id", "import_batches", "CASCADE"),
    ]


def transaction_detail_columns() -> list[sa.Column[Any]]:
    """The booking data of a transaction plus bookkeeping columns."""
    return [
        sa.Column("booking_date", sa.Date(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("counterparty_name", sa.Text(), nullable=True),
        sa.Column("counterparty_account", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("transaction_code", sa.Text(), nullable=True),
        sa.Column("transaction_type", sa.Text(), nullable=True),
        sa.Column("balance_after_cents", sa.Integer(), nullable=True),
        sa.Column("bank_tag", sa.Text(), nullable=True),
        sa.Column("is_internal_transfer", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("raw_data", sa.Text(), nullable=False),
        created_at_column(),
    ]


def create_transaction_indexes() -> None:
    """Indexes for the common filters: account, period, counterparty and amount."""
    op.create_index(
        "ix_transactions_account_id_booking_date", "transactions", ["account_id", "booking_date"]
    )
    for column in ("import_batch_id", "booking_date", "amount_cents", "counterparty_account"):
        op.create_index(f"ix_transactions_{column}", "transactions", [column])


def create_transaction_labels() -> None:
    """Many-to-many link between transactions and labels."""
    op.create_table(
        "transaction_labels",
        foreign_key_column("transaction_labels", "transaction_id", "transactions", "CASCADE"),
        foreign_key_column("transaction_labels", "label_id", "labels", "CASCADE"),
        sa.Column("source", sa.Text(), nullable=False),
        created_at_column(),
        sa.PrimaryKeyConstraint("transaction_id", "label_id", name="pk_transaction_labels"),
        sa.CheckConstraint(
            "source IN ('manual', 'bulk', 'rule')", name="ck_transaction_labels_valid_source"
        ),
    )
    op.create_index(
        "ix_transaction_labels_label_id_transaction_id",
        "transaction_labels",
        ["label_id", "transaction_id"],
    )
