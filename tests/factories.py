"""Create test rows directly in the database."""

from datetime import date
from itertools import count
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import KIND_LABEL, Account, ImportBatch, Label, Transaction, TransactionTag

_fingerprints = count()


def make_account(session: Session, number: str = "NL00TEST0000000001") -> Account:
    """Existing or new own account with this number."""
    account = session.scalar(select(Account).where(Account.account_number == number))
    if account is None:
        account = Account(institution="ING", account_number=number, account_type="checking")
        session.add(account)
        session.flush()
    return account


def make_batch(session: Session) -> ImportBatch:
    """The single import batch used by factory transactions."""
    batch = session.scalar(select(ImportBatch).where(ImportBatch.filename == "factory.csv"))
    if batch is None:
        batch = ImportBatch(
            filename="factory.csv",
            file_sha256="f" * 64,
            importer_name="ing_checking",
            rows_total=0,
            rows_imported=0,
            rows_duplicate=0,
            rows_failed=0,
        )
        session.add(batch)
        session.flush()
    return batch


def make_transaction(session: Session, **fields: Any) -> Transaction:
    """A transaction with sensible defaults; override any column via keyword arguments."""
    defaults: dict[str, Any] = {
        "booking_date": date(2026, 1, 15),
        "amount_cents": -1000,
        "currency": "EUR",
        "description": "Test",
        "counterparty_name": "Test",
        "fingerprint": f"fp{next(_fingerprints)}",
        "raw_data": "{}",
    }
    account = fields.pop("account", None) or make_account(session)
    transaction = Transaction(
        account_id=account.id, import_batch_id=make_batch(session).id, **(defaults | fields)
    )
    session.add(transaction)
    session.flush()
    return transaction


def make_label(
    session: Session, name: str, parent: Label | None = None, kind: str = KIND_LABEL
) -> Label:
    """A new label (or tag, with kind)."""
    label = Label(name=name, kind=kind, parent_id=parent.id if parent else None)
    session.add(label)
    session.flush()
    return label


def attach(session: Session, transaction: Transaction, label: Label) -> None:
    """Give the transaction the label (replacing its label) or the tag."""
    if label.is_tag:
        session.add(
            TransactionTag(transaction_id=transaction.id, label_id=label.id, source="manual")
        )
    else:
        transaction.label_id = label.id
        transaction.label_source = "manual"
    session.flush()


def dutch_iban(bank_code: str, account: str) -> str:
    """A Dutch IBAN with correct check digits, e.g. dutch_iban("NNBA", "0123456789")."""
    rearranged = f"{bank_code}{account}NL00"
    digits = "".join(str(int(character, 36)) for character in rearranged)
    check = 98 - int(digits) % 97
    return f"NL{check:02d}{bank_code}{account}"
