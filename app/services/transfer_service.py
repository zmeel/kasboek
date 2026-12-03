"""Detect internal transfers: money moving between the user's own accounts."""

from typing import Any

from sqlalchemy import case, or_, select, union, update
from sqlalchemy.orm import Session

from app.db.models import Account, Transaction
from app.services.mirror_service import sync_manual_accounts


def mark_internal_transfers(session: Session) -> None:
    """Recompute the flag for every transaction the user did not set by hand.

    A transaction is internal when its counterparty account is one of the own accounts
    (or the extra number of one), or when the bank file itself says so (investments).
    Running this after every import makes the result independent of import order.
    Afterwards the mirror bookings on manual accounts follow the new flags.
    """
    to_own_account = Transaction.counterparty_account.in_(own_account_numbers())
    is_internal = case((or_(to_own_account, Transaction.is_internal_by_import), True), else_=False)
    session.execute(
        update(Transaction)
        .where(Transaction.is_internal_transfer_manual.is_(False))
        .values(is_internal_transfer=is_internal)
    )
    sync_manual_accounts(session)


def own_account_numbers() -> Any:
    """Account numbers and extra numbers (alias_number) of all own accounts."""
    numbers = select(Account.account_number).where(Account.is_own)
    aliases = select(Account.alias_number).where(Account.is_own, Account.alias_number.is_not(None))
    return union(numbers, aliases)


def set_internal_transfer(session: Session, transaction_id: int, is_internal: bool) -> None:
    """Set the flag by hand; automatic detection leaves this transaction alone afterwards."""
    session.execute(
        update(Transaction)
        .where(Transaction.id == transaction_id)
        .values(is_internal_transfer=is_internal, is_internal_transfer_manual=True)
    )
    sync_manual_accounts(session)
    session.commit()
