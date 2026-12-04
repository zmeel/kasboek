"""Search transactions: one page of results plus totals over all results."""

import json
import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import UnaryExpression, case, func, select
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy.sql.base import ExecutableOption

from app.db.models import Account, Label, Transaction, TransactionTag
from app.db.queries import TransactionFilter, filter_conditions

PAGE_SIZE = 50


class SortOrder(StrEnum):
    """Available orderings of the result list."""

    NEWEST = "nieuwste"
    OLDEST = "oudste"
    LARGEST_OUT = "grootste_uitgave"
    LARGEST_IN = "grootste_inkomst"


@dataclass(frozen=True)
class Totals:
    """Count and sums over every transaction matching a filter.

    Income and expenses leave out internal transfers (money between own accounts).
    """

    count: int
    income_cents: int
    expense_cents: int
    transfer_count: int

    @property
    def net_cents(self) -> int:
        """Income plus (negative) expenses."""
        return self.income_cents + self.expense_cents


@dataclass(frozen=True)
class SearchPage:
    """One page of results and the totals over all results."""

    transactions: list[Transaction]
    totals: Totals
    page: int
    page_count: int


def search_transactions(
    session: Session, search: TransactionFilter, page: int = 1, order: SortOrder = SortOrder.NEWEST
) -> SearchPage:
    """The requested page (clamped to the valid range) of matching transactions."""
    totals = calculate_totals(session, search)
    page_count = max(1, math.ceil(totals.count / PAGE_SIZE))
    page = min(max(1, page), page_count)
    query = (
        select(Transaction)
        .where(*filter_conditions(search))
        .options(*eager_loads())
        .order_by(*sort_columns(order))
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
    )
    return SearchPage(list(session.scalars(query)), totals, page, page_count)


def calculate_totals(session: Session, search: TransactionFilter) -> Totals:
    """Count, income, expenses and transfer count of all matches, in one query."""
    amount = Transaction.amount_cents
    is_transfer = Transaction.is_internal_transfer.is_(True)
    counts_as_money = Transaction.is_internal_transfer.is_(False)
    query = select(
        func.count(Transaction.id),
        func.coalesce(func.sum(case((counts_as_money & (amount > 0), amount), else_=0)), 0),
        func.coalesce(func.sum(case((counts_as_money & (amount < 0), amount), else_=0)), 0),
        func.coalesce(func.sum(case((is_transfer, 1), else_=0)), 0),
    ).where(*filter_conditions(search))
    count, income, expenses, transfers = session.execute(query).one()
    return Totals(count, income, expenses, transfers)


def sort_columns(order: SortOrder) -> list[UnaryExpression[Any]]:
    """ORDER BY columns; the id keeps the order stable for equal values."""
    by_order: dict[SortOrder, list[UnaryExpression[Any]]] = {
        SortOrder.NEWEST: [Transaction.booking_date.desc(), Transaction.id.desc()],
        SortOrder.OLDEST: [Transaction.booking_date.asc(), Transaction.id.asc()],
        SortOrder.LARGEST_OUT: [Transaction.amount_cents.asc(), Transaction.id.desc()],
        SortOrder.LARGEST_IN: [Transaction.amount_cents.desc(), Transaction.id.desc()],
    }
    return by_order[order]


def eager_loads() -> list[ExecutableOption]:
    """Load account, label (with its main label) and tags together with the transactions."""
    return [
        joinedload(Transaction.account),
        joinedload(Transaction.label).joinedload(Label.parent),
        selectinload(Transaction.tag_links).joinedload(TransactionTag.tag),
    ]


def get_transaction(session: Session, transaction_id: int) -> Transaction | None:
    """One transaction with its account, label and tags, or None."""
    query = select(Transaction).where(Transaction.id == transaction_id).options(*eager_loads())
    return session.scalar(query)


def raw_fields(transaction: Transaction) -> dict[str, str]:
    """The original CSV row of the transaction."""
    fields: dict[str, str] = json.loads(transaction.raw_data)
    return fields


def list_accounts(session: Session) -> list[Account]:
    """All accounts, for filter choices."""
    return list(session.scalars(select(Account).order_by(Account.account_type, Account.id)))


def list_transaction_types(session: Session) -> list[str]:
    """All distinct transaction types present, for filter choices."""
    query = (
        select(Transaction.transaction_type)
        .where(Transaction.transaction_type.is_not(None))
        .distinct()
        .order_by(Transaction.transaction_type)
    )
    return [value for value in session.scalars(query) if value is not None]
