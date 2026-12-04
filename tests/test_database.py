"""Tests for the schema created by the Alembic migrations."""

from datetime import date
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.migrations import alembic_config
from app.db.models import (
    Account,
    Base,
    ImportBatch,
    Label,
    Transaction,
    TransactionTag,
)

EXPECTED_TABLES = {
    "accounts",
    "import_batches",
    "transactions",
    "labels",
    "transaction_labels",
    "label_rules",
}


def test_migration_creates_all_tables(engine: Engine) -> None:
    assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES


def test_migration_matches_models(engine: Engine) -> None:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        differences = compare_metadata(context, Base.metadata)
    assert differences == []


def test_downgrade_removes_all_tables(db_path: Path, engine: Engine) -> None:
    command.downgrade(alembic_config(db_path), "base")
    assert not EXPECTED_TABLES & set(inspect(engine).get_table_names())


def test_foreign_keys_are_enforced(session: Session) -> None:
    assert session.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
    session.add(make_transaction(account_id=999, import_batch_id=999))
    with pytest.raises(IntegrityError):
        session.commit()


def test_same_fingerprint_on_same_account_is_rejected(session: Session) -> None:
    account, batch = add_account_and_batch(session)
    session.add(make_transaction(account.id, batch.id, fingerprint="abc"))
    session.add(make_transaction(account.id, batch.id, fingerprint="abc"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_label_names_are_unique_ignoring_case(session: Session) -> None:
    session.add_all([Label(name="Boodschappen"), Label(name="boodschappen")])
    with pytest.raises(IntegrityError):
        session.commit()


def test_unknown_tag_source_is_rejected(session: Session) -> None:
    transaction, tag = add_labelled_transaction(session)
    session.add(TransactionTag(transaction_id=transaction.id, label_id=tag.id, source="x"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_deleting_a_tag_removes_its_links(session: Session) -> None:
    transaction, tag = add_labelled_transaction(session)
    link_tag(session, transaction, tag)
    session.execute(text("DELETE FROM labels WHERE id = :id"), {"id": tag.id})
    session.commit()
    assert session.scalars(select(TransactionTag)).all() == []


def test_deleting_a_label_leaves_its_transactions_without_label(session: Session) -> None:
    transaction, label = add_labelled_transaction(session)
    transaction.label_id = label.id
    session.commit()
    session.execute(text("DELETE FROM labels WHERE id = :id"), {"id": label.id})
    session.commit()
    session.refresh(transaction)
    assert transaction.label_id is None


def test_deleting_an_import_batch_removes_its_transactions(session: Session) -> None:
    account, batch = add_account_and_batch(session)
    session.add(make_transaction(account.id, batch.id))
    session.commit()
    session.execute(text("DELETE FROM import_batches WHERE id = :id"), {"id": batch.id})
    session.commit()
    assert session.scalars(select(Transaction)).all() == []


def test_amounts_are_stored_as_integers(session: Session) -> None:
    account, batch = add_account_and_batch(session)
    session.add(make_transaction(account.id, batch.id, amount_cents=-2345))
    session.commit()
    stored = session.execute(text("SELECT typeof(amount_cents) FROM transactions")).scalar_one()
    assert stored == "integer"


def add_account_and_batch(session: Session) -> tuple[Account, ImportBatch]:
    """Insert one account and one import batch."""
    account = Account(
        institution="ING", account_number="NL00TEST0000000001", account_type="checking"
    )
    batch = ImportBatch(
        filename="test.csv",
        file_sha256="0" * 64,
        importer_name="test",
        rows_total=0,
        rows_imported=0,
        rows_duplicate=0,
        rows_failed=0,
    )
    session.add_all([account, batch])
    session.flush()
    return account, batch


def add_labelled_transaction(session: Session) -> tuple[Transaction, Label]:
    """Insert a transaction and a label (not yet linked)."""
    account, batch = add_account_and_batch(session)
    transaction = make_transaction(account.id, batch.id)
    label = Label(name="Boodschappen")
    session.add_all([transaction, label])
    session.flush()
    return transaction, label


def link_tag(session: Session, transaction: Transaction, tag: Label) -> None:
    """Give the transaction the tag."""
    session.add(TransactionTag(transaction_id=transaction.id, label_id=tag.id, source="manual"))
    session.commit()


def make_transaction(
    account_id: int, import_batch_id: int, fingerprint: str = "f1", amount_cents: int = -100
) -> Transaction:
    """A minimal valid transaction."""
    return Transaction(
        account_id=account_id,
        import_batch_id=import_batch_id,
        booking_date=date(2026, 1, 15),
        amount_cents=amount_cents,
        currency="EUR",
        fingerprint=fingerprint,
        raw_data="{}",
    )
