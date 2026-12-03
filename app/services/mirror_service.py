"""Mirror bookings: the other side of transfers to own accounts that cannot be imported.

Some own accounts have no bank file (for example savings at another bank). Every internal
transfer from an imported account to such a manual account gets a mirror on the manual
account with the opposite amount. Together with bookings entered by hand (interest) the
mirrors give the manual account a running balance, so it counts in the wealth overview.

Mirrors are derived data: ``sync_manual_accounts`` adds missing ones and removes those that
no longer match, so the result does not depend on the order of imports and changes. A
mirror shares the import batch of its original, so undoing that import removes it too.
"""

import json
from typing import Any

from sqlalchemy import (
    ColumnElement,
    DateTime,
    Select,
    Subquery,
    Text,
    cast,
    delete,
    exists,
    func,
    insert,
    literal,
    select,
    update,
)
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import SQLCoreOperations

from app.db.models import ORIGIN_IMPORT, ORIGIN_MIRROR, Account, Transaction, utc_now

MIRROR_FINGERPRINT_PREFIX = "mirror:"
MIRROR_COLUMNS = (
    "account_id",
    "import_batch_id",
    "booking_date",
    "amount_cents",
    "currency",
    "counterparty_name",
    "counterparty_account",
    "description",
    "notes",
    "transaction_code",
    "transaction_type",
    "is_internal_transfer",
    "fingerprint",
    "raw_data",
    "origin",
    "mirror_of_id",
    "created_at",
)


def sync_manual_accounts(session: Session) -> None:
    """Bring mirrors and running balances of all manual accounts up to date.

    Call this after the internal transfer flags have been recomputed.
    """
    remove_stale_mirrors(session)
    add_missing_mirrors(session)
    recompute_manual_balances(session)


def remove_stale_mirrors(session: Session) -> None:
    """Delete mirrors whose original is no longer a transfer to their (manual) account."""
    session.execute(
        delete(Transaction)
        .where(Transaction.origin == ORIGIN_MIRROR, ~mirror_still_valid())
        .execution_options(synchronize_session=False)
    )


def mirror_still_valid() -> ColumnElement[bool]:
    """The original exists, is internal and goes to the manual account of the mirror."""
    original = aliased(Transaction)
    manual_number = (
        select(Account.account_number)
        .where(Account.id == Transaction.account_id, Account.is_manual.is_(True))
        .scalar_subquery()
    )
    return exists().where(
        original.id == Transaction.mirror_of_id,
        original.is_internal_transfer.is_(True),
        original.counterparty_account == manual_number,
    )


def add_missing_mirrors(session: Session) -> None:
    """Insert a mirror for every internal transfer to a manual account that has none yet."""
    statement = insert(Transaction).from_select(MIRROR_COLUMNS, missing_mirror_rows())
    session.execute(statement)


def missing_mirror_rows() -> Select[*tuple[Any, ...]]:
    """The mirror rows to insert, one per imported transfer to a manual account."""
    source = aliased(Account)
    target = aliased(Account)
    return (
        select(*mirror_values(source, target))
        .join(source, source.id == Transaction.account_id)
        .join(target, target.account_number == Transaction.counterparty_account)
        .where(
            target.is_manual.is_(True),
            target.id != source.id,
            Transaction.origin == ORIGIN_IMPORT,
            Transaction.is_internal_transfer.is_(True),
            ~has_mirror(),
        )
    )


def mirror_values(source: type[Account], target: type[Account]) -> list[SQLCoreOperations[Any]]:
    """Column values of a mirror, in the order of MIRROR_COLUMNS."""
    return [
        target.id,
        Transaction.import_batch_id,
        Transaction.booking_date,
        -Transaction.amount_cents,
        Transaction.currency,
        func.coalesce(source.name, source.account_number),
        source.account_number,
        Transaction.description,
        Transaction.notes,
        Transaction.transaction_code,
        Transaction.transaction_type,
        literal(True),
        literal(MIRROR_FINGERPRINT_PREFIX) + cast(Transaction.id, Text),
        literal(json.dumps({})),
        literal(ORIGIN_MIRROR),
        Transaction.id,
        literal(utc_now(), DateTime()),
    ]


def has_mirror() -> ColumnElement[bool]:
    """The transaction already has a mirror."""
    mirror = aliased(Transaction)
    return exists().where(mirror.mirror_of_id == Transaction.id)


def recompute_manual_balances(session: Session) -> None:
    """Store the running balance on every booking of the manual accounts."""
    running = running_balances()
    session.execute(
        update(Transaction)
        .where(Transaction.id == running.c.transaction_id)
        .values(balance_after_cents=running.c.balance)
        .execution_options(synchronize_session=False)
    )


def running_balances() -> Subquery:
    """Per booking on a manual account: the sum of all its bookings up to and including
    this one, in date order (and order of entry within a day)."""
    balance = func.sum(Transaction.amount_cents).over(
        partition_by=Transaction.account_id,
        order_by=(Transaction.booking_date, Transaction.id),
    )
    return (
        select(Transaction.id.label("transaction_id"), balance.label("balance"))
        .join(Account, Account.id == Transaction.account_id)
        .where(Account.is_manual.is_(True))
        .subquery()
    )
