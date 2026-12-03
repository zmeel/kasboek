"""Detect internal transfers: money moving between the user's own accounts."""

from sqlalchemy import case, select, update
from sqlalchemy.orm import Session

from app.db.models import Account, Transaction
from app.services.mirror_service import sync_manual_accounts


def mark_internal_transfers(session: Session) -> None:
    """Recompute the flag for every transaction the user did not set by hand.

    A transaction is internal when its counterparty account is one of the own accounts.
    Running this after every import makes the result independent of import order.
    Afterwards the mirror bookings on manual accounts follow the new flags.
    """
    own_accounts = select(Account.account_number).where(Account.is_own)
    is_internal = case((Transaction.counterparty_account.in_(own_accounts), True), else_=False)
    session.execute(
        update(Transaction)
        .where(Transaction.is_internal_transfer_manual.is_(False))
        .values(is_internal_transfer=is_internal)
    )
    sync_manual_accounts(session)


def set_internal_transfer(session: Session, transaction_id: int, is_internal: bool) -> None:
    """Set the flag by hand; automatic detection leaves this transaction alone afterwards."""
    session.execute(
        update(Transaction)
        .where(Transaction.id == transaction_id)
        .values(is_internal_transfer=is_internal, is_internal_transfer_manual=True)
    )
    sync_manual_accounts(session)
    session.commit()
