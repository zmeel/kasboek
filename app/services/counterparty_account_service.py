"""Overview of all counterparty account numbers (IBANs) with their transactions."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, Select, case, func, select
from sqlalchemy.orm import Session

from app.db.models import Account, Transaction
from app.db.queries import LIKE_ESCAPE, escape_like


class AccountSort(StrEnum):
    """Orderings of the overview (values are the Dutch URL values)."""

    COUNT = "aantal"
    NAME = "naam"
    LAST = "laatste"
    EXPENSES = "uitgaven"
    INCOME = "inkomsten"


@dataclass(frozen=True)
class CounterpartyAccount:
    """One counterparty account number and what was booked with it."""

    account_number: str
    name: str | None
    transaction_count: int
    income_cents: int
    expense_cents: int
    last_date: date
    is_own: bool


COUNT = func.count(Transaction.id)
NAME = func.max(Transaction.counterparty_name)
LAST_DATE = func.max(Transaction.booking_date)
INCOME = func.sum(case((Transaction.amount_cents > 0, Transaction.amount_cents), else_=0))
EXPENSES = func.sum(case((Transaction.amount_cents < 0, Transaction.amount_cents), else_=0))
ORDERINGS: dict[AccountSort, tuple[Any, ...]] = {
    AccountSort.COUNT: (COUNT.desc(),),
    AccountSort.NAME: (func.lower(NAME),),
    AccountSort.LAST: (LAST_DATE.desc(),),
    AccountSort.EXPENSES: (EXPENSES,),
    AccountSort.INCOME: (INCOME.desc(),),
}


def counterparty_accounts(
    session: Session,
    search: str | None = None,
    order: AccountSort = AccountSort.COUNT,
    limit: int | None = None,
) -> list[CounterpartyAccount]:
    """Every counterparty account number (optionally containing the search text)."""
    query = overview_query().order_by(*ORDERINGS[order], Transaction.counterparty_account)
    if search and search.strip():
        query = query.having(matches(search.strip()))
    own = own_numbers(session)
    return [
        CounterpartyAccount(number, name, count, income, expenses, last, number in own)
        for number, name, count, income, expenses, last in session.execute(query.limit(limit))
    ]


def overview_query() -> Select[*tuple[Any, ...]]:
    """Number, name, count, income, expenses and last date per counterparty account."""
    return (
        select(Transaction.counterparty_account, NAME, COUNT, INCOME, EXPENSES, LAST_DATE)
        .where(Transaction.counterparty_account.is_not(None))
        .group_by(Transaction.counterparty_account)
    )


def matches(search: str) -> ColumnElement[bool]:
    """HAVING condition: the number or the name contains the search text."""
    pattern = f"%{escape_like(search)}%"
    return Transaction.counterparty_account.ilike(pattern, escape=LIKE_ESCAPE) | NAME.ilike(
        pattern, escape=LIKE_ESCAPE
    )


def own_numbers(session: Session) -> set[str]:
    """Account numbers and extra numbers of the own accounts."""
    rows = session.execute(select(Account.account_number, Account.alias_number))
    return {number for row in rows for number in row if number}
