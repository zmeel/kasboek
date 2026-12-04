"""Tests for importing files, deduplication, undo and internal transfer detection."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import KIND_TAG, Account, Label, Transaction, TransactionTag
from app.importers.registry import UnknownFormatError
from app.services.import_service import (
    AlreadyImportedError,
    delete_import_batch,
    list_import_batches,
    preview_import,
    run_import,
)
from app.services.transfer_service import mark_internal_transfers, set_internal_transfer
from tests.helpers import fixture_bytes

JAN_FEB = "ing_checking_jan_feb.csv"
FEB_MAR = "ing_checking_feb_mar.csv"
SAVINGS = "ing_savings.csv"
ERRORS = "ing_checking_errors.csv"


def import_fixture(session: Session, name: str) -> int:
    """Import a fixture file and return the batch id."""
    return run_import(session, name, fixture_bytes(name)).id


def transaction_count(session: Session) -> int:
    """Number of stored transactions."""
    return session.scalar(select(func.count()).select_from(Transaction)) or 0


def transfer_flags(session: Session) -> dict[str, bool]:
    """Internal transfer flag per description (or type, when there is no description)."""
    columns = (Transaction.description, Transaction.transaction_type)
    rows = session.execute(select(*columns, Transaction.is_internal_transfer))
    return {str(description or kind): flag for description, kind, flag in rows}


def test_import_stores_all_rows(session: Session) -> None:
    batch = run_import(session, JAN_FEB, fixture_bytes(JAN_FEB))
    assert (batch.rows_total, batch.rows_imported, batch.rows_duplicate) == (6, 6, 0)
    assert transaction_count(session) == 6


def test_identical_coffees_on_one_day_are_both_kept(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    query = select(func.count()).where(Transaction.description == "Pin Koffiebar UTRECHT NLD")
    assert session.scalar(query) == 2


def test_overlapping_exports_do_not_create_duplicates(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    batch = run_import(session, FEB_MAR, fixture_bytes(FEB_MAR))
    assert (batch.rows_imported, batch.rows_duplicate) == (2, 2)
    assert transaction_count(session) == 8


def test_same_file_twice_is_refused(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    with pytest.raises(AlreadyImportedError):
        import_fixture(session, JAN_FEB)
    assert transaction_count(session) == 6


def test_unreadable_rows_are_reported_and_the_rest_imported(session: Session) -> None:
    batch = run_import(session, ERRORS, fixture_bytes(ERRORS))
    assert (batch.rows_total, batch.rows_imported, batch.rows_failed) == (5, 1, 4)


def test_preview_reports_errors_with_line_numbers(session: Session) -> None:
    preview = preview_import(session, ERRORS, fixture_bytes(ERRORS))
    assert [error.line_number for error in preview.errors] == [3, 4, 5, 6]
    assert "Ongeldig bedrag" in preview.errors[0].message


def test_preview_counts_new_and_duplicate_rows_without_storing(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    preview = preview_import(session, FEB_MAR, fixture_bytes(FEB_MAR))
    assert (preview.rows_new, preview.rows_duplicate) == (2, 2)
    assert preview.importer_display_name == "ING betaalrekening"
    assert preview.account_numbers == ["NL00TEST0000000001"]
    assert transaction_count(session) == 6


def test_unknown_file_format_is_refused(session: Session) -> None:
    with pytest.raises(UnknownFormatError):
        run_import(session, "x.csv", b'"Datum";"Bedrag"\n"20260101";"1,00"\n')


def test_accounts_are_created_with_type_and_name(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    import_fixture(session, SAVINGS)
    accounts = {account.account_number: account for account in session.scalars(select(Account))}
    assert accounts["NL00TEST0000000001"].account_type == "checking"
    assert accounts["T1234567"].account_type == "savings"
    assert accounts["T1234567"].name == "Oranje Spaarrekening"


def test_transfers_are_detected_whatever_the_import_order(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    assert transfer_flags(session)["Oranje Spaarrekening"] is False
    import_fixture(session, SAVINGS)
    flags = transfer_flags(session)
    assert flags["Oranje Spaarrekening"] is True
    assert flags["Overboeking van betaalrekening NL00TEST0000000001"] is True


def test_interest_and_salary_are_not_internal_transfers(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    import_fixture(session, SAVINGS)
    flags = transfer_flags(session)
    assert flags["Rente"] is False
    assert flags["Werkgever Test BV"] is False


def test_manual_transfer_flag_survives_detection(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    salary = session.scalar(select(Transaction).where(Transaction.amount_cents == 300000))
    assert salary is not None
    set_internal_transfer(session, salary.id, True)
    mark_internal_transfers(session)
    session.commit()
    session.refresh(salary)
    assert salary.is_internal_transfer is True


def test_deleting_a_batch_removes_transactions_labels_and_empty_accounts(session: Session) -> None:
    batch_id = import_fixture(session, SAVINGS)
    transaction = session.scalars(select(Transaction)).first()
    assert transaction is not None
    label, tag = Label(name="Sparen"), Label(name="Buffer", kind=KIND_TAG)
    session.add_all([label, tag])
    session.flush()
    transaction.label_id = label.id
    session.add(TransactionTag(transaction_id=transaction.id, label_id=tag.id, source="manual"))
    session.commit()
    assert delete_import_batch(session, batch_id) is True
    assert transaction_count(session) == 0
    assert session.scalars(select(TransactionTag)).all() == []
    assert session.scalars(select(Account)).all() == []


def test_deleting_savings_import_unmarks_transfers(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    savings_batch = import_fixture(session, SAVINGS)
    delete_import_batch(session, savings_batch)
    assert transfer_flags(session)["Oranje Spaarrekening"] is False


def test_deleting_unknown_batch_returns_false(session: Session) -> None:
    assert delete_import_batch(session, 999) is False


def test_batches_are_listed_newest_first(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    import_fixture(session, SAVINGS)
    names = [item.importer_display_name for item in list_import_batches(session)]
    assert names == ["ING spaarrekening", "ING betaalrekening"]


def test_raw_csv_row_is_kept(session: Session) -> None:
    import_fixture(session, JAN_FEB)
    raw = session.scalar(select(Transaction.raw_data).where(Transaction.amount_cents == -450))
    assert raw is not None
    assert '"Naam / Omschrijving": "Pin  Bakkerij De Test UTRECHT NLD"' in raw
