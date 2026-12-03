"""Bookings on manual accounts (own accounts without import): mirrors of transfers and
bookings entered by hand, such as interest.

A booking entered by hand counts as income (or as expense when negative), like interest
on a savings account. The running balance of the account is recomputed after every change.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import ColumnElement, case, delete, func, select
from sqlalchemy.orm import Session

from app.db.models import ORIGIN_MANUAL, ORIGIN_MIRROR, Account, Transaction
from app.money import parse_amount
from app.services.account_service import AccountError, require_account
from app.services.mirror_service import recompute_manual_balances

DEFAULT_DESCRIPTION = "Rente"
MANUAL_TRANSACTION_TYPE = "Handmatige boeking"
MANUAL_FINGERPRINT_PREFIX = "manual:"


@dataclass(frozen=True)
class BookingInput:
    """What the user fills in for a booking by hand."""

    booking_date: str
    amount: str
    description: str | None


@dataclass(frozen=True)
class ManualAccountSummary:
    """Totals of a manual account; withdrawn is negative."""

    deposited_cents: int
    withdrawn_cents: int
    entered_cents: int
    balance_cents: int
    booking_count: int


def manual_account(session: Session, account_id: int) -> Account:
    """The account, which must have been added by hand."""
    account = require_account(session, account_id)
    if not account.is_manual:
        raise AccountError("Boekingen toevoegen kan alleen bij rekeningen zonder import.")
    return account


def account_bookings(session: Session, account_id: int) -> list[Transaction]:
    """All bookings of the account, newest first."""
    query = (
        select(Transaction)
        .where(Transaction.account_id == account_id)
        .order_by(Transaction.booking_date.desc(), Transaction.id.desc())
    )
    return list(session.scalars(query))


def account_summary(session: Session, account_id: int) -> ManualAccountSummary:
    """Deposits and withdrawals (mirrors), bookings by hand, balance and count."""
    is_mirror = Transaction.origin == ORIGIN_MIRROR
    amount = Transaction.amount_cents
    query = select(
        sum_where(is_mirror & (amount > 0)),
        sum_where(is_mirror & (amount < 0)),
        sum_where(Transaction.origin == ORIGIN_MANUAL),
        func.coalesce(func.sum(amount), 0),
        func.count(Transaction.id),
    ).where(Transaction.account_id == account_id)
    return ManualAccountSummary(*session.execute(query).one())


def sum_where(condition: ColumnElement[bool]) -> ColumnElement[int]:
    """Sum of the amounts of the rows that meet the condition (0 when there are none)."""
    return func.coalesce(func.sum(case((condition, Transaction.amount_cents), else_=0)), 0)


def add_manual_booking(session: Session, account_id: int, data: BookingInput) -> Transaction:
    """Book an amount (for example interest) on a manual account."""
    account = manual_account(session, account_id)
    booking = Transaction(
        account_id=account.id,
        booking_date=validated_date(data.booking_date),
        amount_cents=validated_amount(data.amount),
        currency=account.currency,
        counterparty_name=account.institution,
        description=" ".join((data.description or "").split()) or DEFAULT_DESCRIPTION,
        transaction_type=MANUAL_TRANSACTION_TYPE,
        fingerprint=MANUAL_FINGERPRINT_PREFIX + uuid.uuid4().hex,
        raw_data=json.dumps({}),
        origin=ORIGIN_MANUAL,
    )
    session.add(booking)
    session.flush()
    recompute_manual_balances(session)
    session.commit()
    return booking


def delete_manual_booking(session: Session, account_id: int, transaction_id: int) -> None:
    """Remove a booking that was entered by hand; mirrors cannot be removed this way."""
    manual_account(session, account_id)
    session.execute(
        delete(Transaction).where(
            Transaction.id == transaction_id,
            Transaction.account_id == account_id,
            Transaction.origin == ORIGIN_MANUAL,
        )
    )
    recompute_manual_balances(session)
    session.commit()


def validated_date(text: str) -> date:
    """The booking date from the form (YYYY-MM-DD)."""
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise AccountError("Vul een geldige datum in.") from None


def validated_amount(text: str) -> int:
    """The amount in cents; not zero. Negative is allowed (for example costs)."""
    try:
        cents = parse_amount(text)
    except ValueError:
        raise AccountError("Vul een bedrag in zoals 12,34 (negatief voor kosten).") from None
    if cents == 0:
        raise AccountError("Het bedrag mag niet 0 zijn.")
    return cents
