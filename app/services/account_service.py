"""Accounts: overview with balances, own accounts added by hand, and suggestions."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import ColumnElement, CompoundSelect, delete, func, select
from sqlalchemy.orm import Session

from app.db.models import ORIGIN_MIRROR, Account, Transaction
from app.iban import bank_name, has_valid_checksum, looks_like_iban
from app.importers.fields import normalize_account_number
from app.services.positions import positions_on
from app.services.transfer_service import mark_internal_transfers

ACCOUNT_TYPES = {
    "checking": "Betaalrekening",
    "savings": "Spaarrekening",
    "deposit": "Depositorekening",
    "investment": "Beleggingsrekening",
    "credit_card": "Creditcard",
    "other": "Overig",
}
MAX_SUGGESTIONS = 50
UNKNOWN_INSTITUTION = "Onbekend"


class AccountError(ValueError):
    """Invalid account input; the message is shown to the user."""


@dataclass(frozen=True)
class AccountInput:
    """What the user fills in for an own account."""

    account_number: str
    name: str | None
    account_type: str


@dataclass(frozen=True)
class AccountOverview:
    """An account with its usage and latest known balance."""

    account: Account
    transaction_count: int
    last_date: date | None
    # Cash plus positions for investment accounts (see positions).
    balance_cents: int | None
    positions_cents: int | None = None


@dataclass(frozen=True)
class Suggestion:
    """A counterparty account that might belong to the user."""

    account_number: str
    counterparty_name: str | None
    institution: str | None
    transaction_count: int
    total_cents: int
    last_date: date


def account_overviews(session: Session) -> list[AccountOverview]:
    """All accounts with transaction count, last date and closing balance."""
    query = (
        select(Account, func.count(Transaction.id), func.max(Transaction.booking_date))
        .outerjoin(Transaction, Transaction.account_id == Account.id)
        .group_by(Account.id)
        .order_by(Account.is_manual, Account.account_type, Account.id)
    )
    positions = positions_on(session, date.today())
    return [
        overview(account, count, last, closing_balance(session, account.id, last), positions)
        for account, count, last in session.execute(query)
    ]


def overview(
    account: Account, count: int, last: date | None, cash: int | None, positions: dict[int, int]
) -> AccountOverview:
    """The overview of one account; the balance includes the value of its positions."""
    value = positions.get(account.id)
    if value is None:
        return AccountOverview(account, count, last, cash)
    return AccountOverview(account, count, last, (cash or 0) + value, value)


def closing_balance(session: Session, account_id: int, last_date: date | None) -> int | None:
    """The balance after the last transaction on the last day, or None if unknown."""
    if last_date is None:
        return None
    query = select(Transaction.amount_cents, Transaction.balance_after_cents).where(
        Transaction.account_id == account_id,
        Transaction.booking_date == last_date,
        Transaction.balance_after_cents.is_not(None),
    )
    rows = session.execute(query)
    return last_in_chain([(amount, balance) for amount, balance in rows if balance is not None])


def last_in_chain(movements: list[tuple[int, int]]) -> int | None:
    """Final balance of one day's (amount, balance after) pairs, whatever their order.

    The final balance is the one no other transaction of that day started from.
    """
    starting_balances = {balance - amount for amount, balance in movements}
    endings = [balance for _, balance in movements if balance not in starting_balances]
    if endings:
        return endings[0]
    return movements[-1][1] if movements else None


def add_own_account(session: Session, data: AccountInput) -> tuple[Account, int]:
    """Register an own account without import. Returns it and how many transactions
    became internal transfers because of it."""
    number = validated_number(session, data.account_number)
    account = Account(
        institution=bank_name(number) or UNKNOWN_INSTITUTION,
        account_number=number,
        name=clean_optional(data.name),
        account_type=validated_type(data.account_type),
        is_manual=True,
    )
    session.add(account)
    before = internal_transfer_count(session)
    mark_internal_transfers(session)
    newly_internal = internal_transfer_count(session) - before
    session.commit()
    return account, newly_internal


def update_account(
    session: Session,
    account_id: int,
    name: str | None,
    account_type: str,
    alias_number: str | None = None,
) -> None:
    """Change the name, type and (for imported accounts) the extra number of an account."""
    account = require_account(session, account_id)
    account.name = clean_optional(name)
    account.account_type = validated_type(account_type)
    if not account.is_manual:
        account.alias_number = validated_alias(session, account, alias_number)
        mark_internal_transfers(session)
    session.commit()


def validated_alias(session: Session, account: Account, raw: str | None) -> str | None:
    """Normalised extra number, or None; it must not belong to another account."""
    number = normalize_account_number(raw or "")
    if number is None or number == account.account_number:
        return None
    others = select(Account.id).where(
        Account.id != account.id,
        (Account.account_number == number) | (Account.alias_number == number),
    )
    if session.scalar(others):
        raise AccountError(f"Rekening {number} hoort al bij een andere rekening.")
    return number


def delete_manual_account(session: Session, account_id: int) -> None:
    """Remove an account that was added by hand, with its mirrors and manual bookings;
    its transfers count again."""
    account = require_account(session, account_id)
    if not account.is_manual:
        raise AccountError("Alleen met de hand toegevoegde rekeningen kunnen hier weg.")
    session.execute(delete(Transaction).where(Transaction.account_id == account_id))
    session.execute(delete(Account).where(Account.id == account_id))
    mark_internal_transfers(session)
    session.commit()


def suggest_own_accounts(session: Session, search: str | None = None) -> list[Suggestion]:
    """Counterparty accounts that are not yet known, most used first."""
    query = (
        select(
            Transaction.counterparty_account,
            func.max(Transaction.counterparty_name),
            func.count(Transaction.id),
            func.sum(Transaction.amount_cents),
            func.max(Transaction.booking_date),
        )
        .where(Transaction.counterparty_account.is_not(None))
        .where(Transaction.counterparty_account.not_in(known_numbers()))
        .group_by(Transaction.counterparty_account)
        .order_by(func.count(Transaction.id).desc())
    )
    if search:
        query = query.having(suggestion_matches(search))
    rows = session.execute(query.limit(MAX_SUGGESTIONS))
    return [to_suggestion(*row) for row in rows]


def known_numbers() -> CompoundSelect[str]:
    """Account numbers and extra numbers of all known accounts."""
    return select(Account.account_number).union(
        select(Account.alias_number).where(Account.alias_number.is_not(None))
    )


def to_suggestion(
    number: str | None, name: str | None, count: int, total: int, last: date
) -> Suggestion:
    """A result row of the suggestion query as a Suggestion."""
    account_number = number or ""
    return Suggestion(account_number, name, bank_name(account_number), count, total, last)


def suggestion_matches(search: str) -> ColumnElement[bool]:
    """HAVING condition: the number or name contains the search text."""
    pattern = f"%{search.strip()}%"
    return Transaction.counterparty_account.ilike(pattern) | func.max(
        Transaction.counterparty_name
    ).ilike(pattern)


def validated_number(session: Session, raw: str) -> str:
    """Normalised account number that is valid and not registered yet."""
    number = normalize_account_number(raw)
    if number is None:
        raise AccountError("Vul een rekeningnummer in.")
    if looks_like_iban(number) and not has_valid_checksum(number):
        raise AccountError(f"{number} is geen geldig IBAN (controlecijfers kloppen niet).")
    if session.scalar(select(Account.id).where(Account.account_number == number)):
        raise AccountError(f"Rekening {number} is al bekend.")
    return number


def validated_type(account_type: str) -> str:
    """A known account type."""
    if account_type not in ACCOUNT_TYPES:
        raise AccountError("Kies een soort rekening.")
    return account_type


def require_account(session: Session, account_id: int) -> Account:
    """The account with this id; raises AccountError if it does not exist."""
    account = session.get(Account, account_id)
    if account is None:
        raise AccountError("Deze rekening bestaat niet (meer).")
    return account


def internal_transfer_count(session: Session) -> int:
    """Number of transactions currently marked as internal transfer (mirrors excluded)."""
    query = select(func.count()).where(
        Transaction.is_internal_transfer.is_(True), Transaction.origin != ORIGIN_MIRROR
    )
    return session.scalar(query) or 0


def clean_optional(text: str | None) -> str | None:
    """Trimmed text with collapsed spaces, or None when empty."""
    cleaned = " ".join((text or "").split())
    return cleaned or None
