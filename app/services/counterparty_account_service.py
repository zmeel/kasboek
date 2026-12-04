"""Overview of all counterparty account numbers (IBANs) with their transactions."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, Select, case, exists, func, select
from sqlalchemy.orm import Session

from app.db.models import Account, Transaction, TransactionLabel
from app.db.queries import LIKE_ESCAPE, escape_like


class AccountSort(StrEnum):
    """Orderings of the overview (values are the Dutch URL values)."""

    COUNT = "aantal"
    NAME = "naam"
    LAST = "laatste"
    EXPENSES = "uitgaven"
    INCOME = "inkomsten"
    UNLABELED = "zonder_label"


@dataclass(frozen=True)
class AccountQuery:
    """Which counterparty accounts to list, and in what order."""

    search: str | None = None
    order: AccountSort = AccountSort.COUNT
    unlabeled_only: bool = False  # only accounts with transactions that have no label
    limit: int | None = None


@dataclass(frozen=True)
class CounterpartyAccount:
    """One counterparty account number and what was booked with it."""

    account_number: str
    name: str | None
    transaction_count: int
    income_cents: int
    expense_cents: int
    last_date: date
    unlabeled_count: int
    is_own: bool


COUNT = func.count(Transaction.id)
NAME = func.max(Transaction.counterparty_name)
LAST_DATE = func.max(Transaction.booking_date)
INCOME = func.sum(case((Transaction.amount_cents > 0, Transaction.amount_cents), else_=0))
EXPENSES = func.sum(case((Transaction.amount_cents < 0, Transaction.amount_cents), else_=0))
HAS_LABEL = exists().where(TransactionLabel.transaction_id == Transaction.id)
UNLABELED = func.sum(case((~HAS_LABEL, 1), else_=0))
ORDERINGS: dict[AccountSort, tuple[Any, ...]] = {
    AccountSort.COUNT: (COUNT.desc(),),
    AccountSort.NAME: (func.lower(NAME),),
    AccountSort.LAST: (LAST_DATE.desc(),),
    AccountSort.EXPENSES: (EXPENSES,),
    AccountSort.INCOME: (INCOME.desc(),),
    AccountSort.UNLABELED: (UNLABELED.desc(),),
}


def counterparty_accounts(
    session: Session, query: AccountQuery | None = None
) -> list[CounterpartyAccount]:
    """Every counterparty account number that fits the query."""
    rows = session.execute(overview_query(query or AccountQuery()))
    own = own_numbers(session)
    return [
        CounterpartyAccount(number, name, count, income, expenses, last, unlabeled, number in own)
        for number, name, count, income, expenses, last, unlabeled in rows
    ]


def overview_query(query: AccountQuery) -> Select[*tuple[Any, ...]]:
    """Number, name, count, income, expenses, last date and unlabeled count per account."""
    statement = (
        select(
            Transaction.counterparty_account, NAME, COUNT, INCOME, EXPENSES, LAST_DATE, UNLABELED
        )
        .where(Transaction.counterparty_account.is_not(None))
        .group_by(Transaction.counterparty_account)
        .order_by(*ORDERINGS[query.order], Transaction.counterparty_account)
        .limit(query.limit)
    )
    if query.search and query.search.strip():
        statement = statement.having(matches(query.search.strip()))
    if query.unlabeled_only:
        statement = statement.having(UNLABELED > 0)
    return statement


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
