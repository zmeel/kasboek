"""Import bank files: preview, import (atomic, without duplicates) and undo an import."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, cast

from sqlalchemy import CursorResult, delete, exists, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.db.models import Account, AccountValuation, ImportBatch, Transaction
from app.importers.base import Importer, NormalizedTransaction, NumberedTransaction, RowError
from app.importers.csv_reading import CsvContent, read_csv, to_record
from app.importers.fingerprint import fingerprints
from app.importers.registry import detect_importer, importer_by_name
from app.services.rule_service import apply_active_rules
from app.services.transfer_service import mark_internal_transfers


class AlreadyImportedError(ValueError):
    """Exactly this file has been imported before."""


@dataclass(frozen=True)
class ParsedRow:
    """A successfully parsed line and its fingerprint."""

    line_number: int
    transaction: NormalizedTransaction
    fingerprint: str


@dataclass(frozen=True)
class ParsedFile:
    """Everything read from one uploaded file."""

    filename: str
    file_sha256: str
    importer: Importer
    rows: list[ParsedRow]
    errors: list[RowError]
    skipped: int

    @property
    def rows_total(self) -> int:
        """Number of data lines in the file."""
        return len(self.rows) + len(self.errors) + self.skipped


@dataclass(frozen=True)
class ImportPreview:
    """What an import would do, shown to the user before confirming."""

    filename: str
    importer_display_name: str
    already_imported: bool
    rows_total: int
    rows_new: int
    rows_duplicate: int
    rows_skipped: int
    errors: list[RowError]
    account_numbers: list[str]
    first_date: date | None
    last_date: date | None


@dataclass(frozen=True)
class BatchOverview:
    """An import batch plus the readable name of its format."""

    batch: ImportBatch
    importer_display_name: str


def parse_file(filename: str, content: bytes) -> ParsedFile:
    """Read and parse an upload. Raises ValueError (Dutch message) for unusable files."""
    csv_content = read_csv(content)
    importer = detect_importer(csv_content.header)
    lines = parse_rows(importer, csv_content)
    kept, finish_errors = importer.finish(lines.parsed)
    prints = fingerprints(item.transaction for item in kept)
    rows = [
        ParsedRow(item.line_number, item.transaction, fingerprint)
        for item, fingerprint in zip(kept, prints, strict=True)
    ]
    errors = sorted(lines.errors + finish_errors, key=lambda error: error.line_number)
    sha256 = hashlib.sha256(content).hexdigest()
    return ParsedFile(filename, sha256, importer, rows, errors, lines.skipped)


@dataclass
class ParsedLines:
    """The result of reading every data line on its own."""

    parsed: list[NumberedTransaction] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    skipped: int = 0


def parse_rows(importer: Importer, csv_content: CsvContent) -> ParsedLines:
    """Parse every data line; collect the ones that fail instead of stopping."""
    lines = ParsedLines()
    for row in csv_content.rows:
        try:
            transaction = importer.parse_row(to_record(csv_content.header, row))
        except ValueError as error:
            lines.errors.append(RowError(row.line_number, str(error)))
            continue
        if transaction is None:
            lines.skipped += 1
        else:
            lines.parsed.append(NumberedTransaction(row.line_number, transaction))
    return lines


def preview_import(session: Session, filename: str, content: bytes) -> ImportPreview:
    """Describe what importing this file would do, without changing anything."""
    parsed = parse_file(filename, content)
    duplicates = count_duplicates(session, parsed)
    dates = [row.transaction.booking_date for row in parsed.rows]
    return ImportPreview(
        filename=filename,
        importer_display_name=parsed.importer.display_name,
        already_imported=is_already_imported(session, parsed.file_sha256),
        rows_total=parsed.rows_total,
        rows_new=len(parsed.rows) - duplicates,
        rows_duplicate=duplicates,
        rows_skipped=parsed.skipped,
        errors=parsed.errors,
        account_numbers=account_numbers(parsed),
        first_date=min(dates, default=None),
        last_date=max(dates, default=None),
    )


def run_import(session: Session, filename: str, content: bytes) -> ImportBatch:
    """Import the file in one database transaction and return the new batch."""
    parsed = parse_file(filename, content)
    if is_already_imported(session, parsed.file_sha256):
        raise AlreadyImportedError("Dit bestand is al eerder geïmporteerd.")
    batch = create_batch(session, parsed)
    imported = insert_transactions(session, parsed, batch.id)
    batch.rows_imported = imported
    batch.rows_duplicate = len(parsed.rows) - imported
    mark_internal_transfers(session)
    apply_active_rules(session, batch.id)
    session.commit()
    return batch


def delete_import_batch(session: Session, batch_id: int) -> bool:
    """Undo an import: remove the batch, its transactions and imported accounts left empty.

    Accounts the user added by hand stay, even without transactions, and so do accounts
    with valuations (they hold work of the user).
    """
    result = session.execute(delete(ImportBatch).where(ImportBatch.id == batch_id))
    has_transactions = exists().where(Transaction.account_id == Account.id)
    has_valuations = exists().where(AccountValuation.account_id == Account.id)
    session.execute(
        delete(Account).where(~has_transactions, ~has_valuations, Account.is_manual.is_(False))
    )
    mark_internal_transfers(session)
    session.commit()
    return cast(CursorResult[Any], result).rowcount > 0


def list_import_batches(session: Session) -> list[BatchOverview]:
    """All imports, newest first."""
    batches = session.scalars(select(ImportBatch).order_by(ImportBatch.id.desc()))
    return [BatchOverview(batch, importer_display_name(batch.importer_name)) for batch in batches]


def importer_display_name(importer_name: str) -> str:
    """Readable name of an importer, or its technical name if it no longer exists."""
    importer = importer_by_name(importer_name)
    return importer.display_name if importer else importer_name


def is_already_imported(session: Session, file_sha256: str) -> bool:
    """True if a file with this hash was imported before."""
    query = select(ImportBatch.id).where(ImportBatch.file_sha256 == file_sha256)
    return session.scalar(query) is not None


def account_numbers(parsed: ParsedFile) -> list[str]:
    """The distinct own account numbers in the file, in order of appearance."""
    return list(dict.fromkeys(row.transaction.account_number for row in parsed.rows))


def count_duplicates(session: Session, parsed: ParsedFile) -> int:
    """How many parsed rows are already in the database."""
    institution = parsed.importer.institution
    known = {
        number: existing_fingerprints(session, institution, number)
        for number in account_numbers(parsed)
    }
    return sum(row.fingerprint in known[row.transaction.account_number] for row in parsed.rows)


def existing_fingerprints(session: Session, institution: str, account_number: str) -> set[str]:
    """Fingerprints of all stored transactions of one account."""
    query = (
        select(Transaction.fingerprint)
        .join(Account)
        .where(Account.institution == institution, Account.account_number == account_number)
    )
    return set(session.scalars(query))


def create_batch(session: Session, parsed: ParsedFile) -> ImportBatch:
    """Register the import; the imported/duplicate counts are filled in afterwards."""
    batch = ImportBatch(
        filename=parsed.filename,
        file_sha256=parsed.file_sha256,
        importer_name=parsed.importer.name,
        rows_total=parsed.rows_total,
        rows_imported=0,
        rows_duplicate=0,
        rows_failed=len(parsed.errors),
    )
    session.add(batch)
    session.flush()
    return batch


def insert_transactions(session: Session, parsed: ParsedFile, batch_id: int) -> int:
    """Insert all rows, silently skipping known fingerprints. Returns the number inserted."""
    account_ids: dict[str, int] = {}
    inserted = 0
    for row in parsed.rows:
        number = row.transaction.account_number
        if number not in account_ids:
            account_ids[number] = get_or_create_account(session, parsed.importer, row.transaction)
        statement = (
            sqlite_insert(Transaction)
            .values(account_id=account_ids[number], import_batch_id=batch_id, **row_values(row))
            .on_conflict_do_nothing(index_elements=["account_id", "fingerprint"])
        )
        inserted += cast(CursorResult[Any], session.execute(statement)).rowcount
    return inserted


def row_values(row: ParsedRow) -> dict[str, Any]:
    """Column values for a new transaction row."""
    transaction = row.transaction
    return {
        "booking_date": transaction.booking_date,
        "amount_cents": transaction.amount_cents,
        "currency": transaction.currency,
        "counterparty_name": transaction.counterparty_name,
        "counterparty_account": transaction.counterparty_account,
        "description": transaction.description,
        "notes": transaction.notes,
        "transaction_code": transaction.transaction_code,
        "transaction_type": transaction.transaction_type,
        "balance_after_cents": transaction.balance_after_cents,
        "bank_tag": transaction.bank_tag,
        "is_internal_by_import": transaction.is_internal_transfer,
        "fingerprint": row.fingerprint,
        "raw_data": json.dumps(transaction.raw, ensure_ascii=False),
    }


def get_or_create_account(
    session: Session, importer: Importer, transaction: NormalizedTransaction
) -> int:
    """Id of the own account for this transaction, creating the account if it is new."""
    account = session.scalar(
        select(Account).where(
            Account.institution == importer.institution,
            Account.account_number == transaction.account_number,
        )
    )
    if account is None:
        account = Account(
            institution=importer.institution,
            account_number=transaction.account_number,
            account_type=importer.account_type,
            currency=transaction.currency,
        )
        session.add(account)
    account.name = account.name or transaction.account_name
    session.flush()
    return account.id
