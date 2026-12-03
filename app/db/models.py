"""SQLAlchemy models. The schema itself is created and changed only via Alembic migrations.

Money columns end in ``_cents`` and hold signed integers: negative = out, positive = in.
Timestamps are stored as naive UTC datetimes.
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

DEFAULT_CURRENCY = "EUR"
DEFAULT_LABEL_COLOR = "#888888"
LABEL_SOURCES = ("manual", "bulk", "rule")
# Where a transaction comes from: a bank file, a mirror of a transfer, or entered by hand.
ORIGIN_IMPORT = "import"
ORIGIN_MIRROR = "mirror"
ORIGIN_MANUAL = "manual"
TRANSACTION_ORIGINS = (ORIGIN_IMPORT, ORIGIN_MIRROR, ORIGIN_MANUAL)
# Where a valuation of investments comes from: a portfolio export or typed in by hand.
VALUATION_PORTFOLIO = "portfolio"
VALUATION_MANUAL = "manual"
VALUATION_SOURCES = (VALUATION_PORTFOLIO, VALUATION_MANUAL)

# Explicit constraint names keep Alembic migrations predictable on SQLite.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utc_now() -> datetime:
    """Current time in UTC, without tzinfo (SQLite stores no time zones)."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Base class for all models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Account(Base):
    """An account at a bank or other financial institution."""

    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("institution", "account_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    institution: Mapped[str] = mapped_column(Text)
    account_number: Mapped[str] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    account_type: Mapped[str] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(String(3), server_default=DEFAULT_CURRENCY)
    is_own: Mapped[bool] = mapped_column(server_default=true())
    is_manual: Mapped[bool] = mapped_column(server_default=false())
    # Another number of the same account, such as the IBAN deposits are sent to when the
    # export itself has no account number (DEGIRO). Transfers to it are internal too.
    alias_number: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    transactions: Mapped[list["Transaction"]] = relationship(back_populates="account")
    valuations: Mapped[list["AccountValuation"]] = relationship(
        back_populates="account", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def display_name(self) -> str:
        """The name the user knows the account by, or else its number."""
        return self.name or self.account_number


class ImportBatch(Base):
    """One imported file. Importing the same file twice is refused via its hash."""

    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(Text)
    file_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    importer_name: Mapped[str] = mapped_column(Text)
    rows_total: Mapped[int]
    rows_imported: Mapped[int]
    rows_duplicate: Mapped[int]
    rows_failed: Mapped[int]
    imported_at: Mapped[datetime] = mapped_column(default=utc_now)

    transactions: Mapped[list["Transaction"]] = relationship(
        back_populates="import_batch", passive_deletes=True
    )


class Transaction(Base):
    """A single booked transaction on one of the accounts."""

    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("account_id", "fingerprint"),
        Index("ix_transactions_account_id_booking_date", "account_id", "booking_date"),
        CheckConstraint(f"origin IN {TRANSACTION_ORIGINS}", name="valid_origin"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"))
    # Empty for manual bookings; a mirror shares the batch of its original.
    import_batch_id: Mapped[int | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), index=True
    )
    booking_date: Mapped[date] = mapped_column(Date, index=True)
    amount_cents: Mapped[int] = mapped_column(index=True)
    currency: Mapped[str] = mapped_column(String(3))
    counterparty_name: Mapped[str | None] = mapped_column(Text)
    counterparty_account: Mapped[str | None] = mapped_column(Text, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    transaction_code: Mapped[str | None] = mapped_column(Text)
    transaction_type: Mapped[str | None] = mapped_column(Text)
    balance_after_cents: Mapped[int | None]
    bank_tag: Mapped[str | None] = mapped_column(Text)
    is_internal_transfer: Mapped[bool] = mapped_column(server_default=false())
    is_internal_transfer_manual: Mapped[bool] = mapped_column(server_default=false())
    # The importer knows it is not income or expense (a share purchase, a deposit).
    is_internal_by_import: Mapped[bool] = mapped_column(server_default=false())
    fingerprint: Mapped[str] = mapped_column(String(64))
    raw_data: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text, server_default=ORIGIN_IMPORT)
    mirror_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    account: Mapped[Account] = relationship(back_populates="transactions")
    import_batch: Mapped[ImportBatch | None] = relationship(back_populates="transactions")
    label_links: Mapped[list["TransactionLabel"]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan", passive_deletes=True
    )


class AccountValuation(Base):
    """Value of the investments (positions, without cash) of an account on a date."""

    __tablename__ = "account_valuations"
    __table_args__ = (
        UniqueConstraint("account_id", "valuation_date"),
        CheckConstraint(f"source IN {VALUATION_SOURCES}", name="valid_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    valuation_date: Mapped[date] = mapped_column(Date)
    positions_value_cents: Mapped[int]
    # The cash the portfolio export reported, to compare with the imported balance.
    reported_cash_cents: Mapped[int | None]
    source: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    account: Mapped[Account] = relationship(back_populates="valuations")


class Label(Base):
    """A user defined label. Labels may be nested via an optional parent."""

    __tablename__ = "labels"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text(collation="NOCASE"), unique=True)
    color: Mapped[str] = mapped_column(String(7), server_default=DEFAULT_LABEL_COLOR)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("labels.id", ondelete="SET NULL"), index=True
    )
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    parent: Mapped["Label | None"] = relationship(remote_side=[id])
    transaction_links: Mapped[list["TransactionLabel"]] = relationship(
        back_populates="label", cascade="all, delete-orphan", passive_deletes=True
    )


class TransactionLabel(Base):
    """Link between a transaction and a label, including how it was assigned."""

    __tablename__ = "transaction_labels"
    __table_args__ = (
        CheckConstraint(f"source IN {LABEL_SOURCES}", name="valid_source"),
        Index("ix_transaction_labels_label_id_transaction_id", "label_id", "transaction_id"),
    )

    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), primary_key=True
    )
    label_id: Mapped[int] = mapped_column(
        ForeignKey("labels.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    transaction: Mapped[Transaction] = relationship(back_populates="label_links")
    label: Mapped[Label] = relationship(back_populates="transaction_links")


class LabelRule(Base):
    """A saved search: every matching transaction gets the label (see rule_service)."""

    __tablename__ = "label_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    label_id: Mapped[int] = mapped_column(ForeignKey("labels.id", ondelete="CASCADE"), index=True)
    filter_json: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    label: Mapped[Label] = relationship()
