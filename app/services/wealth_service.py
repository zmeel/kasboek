"""Balances over time: per account on a given day and at the end of every month.

A balance is known from the "balance after" of the last transaction up to that day.
An account only counts from its first transaction onwards. Accounts added by hand
(without import) get their balance from mirrored transfers and bookings entered by hand
(see mirror_service); without any booking their balance is unknown.
Investment accounts also count the value of their positions (see positions).
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import Subquery, func, select
from sqlalchemy.orm import Session

from app.db.models import Account, Transaction
from app.services.account_service import last_in_chain
from app.services.positions import InvestmentHistory, investment_histories, positions_on

Movements = dict[tuple[int, date], list[tuple[int, int]]]


@dataclass(frozen=True)
class Wealth:
    """Total known balance on one day."""

    day: date
    total_cents: int
    accounts_without_balance: int


@dataclass(frozen=True)
class AccountLine:
    """Month-end balances of one account; None before its first transaction."""

    account: Account
    balances: list[int | None]


@dataclass(frozen=True)
class WealthSeries:
    """Month-end balances per account plus their total."""

    months: list[date]
    lines: list[AccountLine]

    @property
    def totals(self) -> list[int | None]:
        """Sum of the known balances per month; None if no balance is known yet."""
        return [sum_known(line.balances[index] for line in self.lines) for index in self.indexes]

    @property
    def indexes(self) -> range:
        """Positions of the months."""
        return range(len(self.months))


def wealth_on(session: Session, day: date) -> Wealth:
    """Total of all known balances at the end of the day."""
    balances = balances_on(session, day)
    account_count = session.scalar(select(func.count(Account.id))) or 0
    return Wealth(day, sum(balances.values()), account_count - len(balances))


def balances_on(session: Session, day: date) -> dict[int, int]:
    """Balance per account at the end of the day (cash plus positions), where known."""
    balances = cash_balances_on(session, day)
    for account_id, value in positions_on(session, day).items():
        balances[account_id] = balances.get(account_id, 0) + value
    return balances


def cash_balances_on(session: Session, day: date) -> dict[int, int]:
    """Balance after the last transaction up to the day, for accounts with a known balance."""
    last_days = (
        select(Transaction.account_id, func.max(Transaction.booking_date).label("day"))
        .where(Transaction.booking_date <= day, Transaction.balance_after_cents.is_not(None))
        .group_by(Transaction.account_id)
        .subquery()
    )
    return {
        account_id: balance
        for (account_id, _), balance in closing_balances(session, last_days).items()
    }


def month_end_balances(session: Session, months: list[date], end: date) -> WealthSeries:
    """Balance per account at the end of every month (the last month ends at `end`)."""
    month = func.strftime("%Y-%m-01", Transaction.booking_date)
    last_days = (
        select(Transaction.account_id, func.max(Transaction.booking_date).label("day"))
        .where(Transaction.booking_date <= end, Transaction.balance_after_cents.is_not(None))
        .group_by(Transaction.account_id, month)
        .subquery()
    )
    by_account: dict[int, dict[date, int]] = defaultdict(dict)
    for (account_id, day), balance in closing_balances(session, last_days).items():
        by_account[account_id][day.replace(day=1)] = balance
    lines = account_lines(session, by_account, months)
    return WealthSeries(months, with_positions(session, lines, month_ends(months, end)))


def month_ends(months: list[date], end: date) -> list[date]:
    """Last day of every month, but not after `end`."""
    next_months = [(month + timedelta(days=32)).replace(day=1) for month in months]
    return [min(end, first - timedelta(days=1)) for first in next_months]


def with_positions(
    session: Session, lines: list[AccountLine], days: list[date]
) -> list[AccountLine]:
    """The lines with the value of the positions of investment accounts added."""
    histories = investment_histories(session)
    return [
        AccountLine(
            line.account, add_positions(line.balances, histories.get(line.account.id), days)
        )
        for line in lines
    ]


def add_positions(
    balances: list[int | None], history: InvestmentHistory | None, days: list[date]
) -> list[int | None]:
    """Each balance plus the positions on its day."""
    if history is None:
        return balances
    return [
        sum_known((balance, history.positions_on(day)))
        for balance, day in zip(balances, days, strict=True)
    ]


def account_lines(
    session: Session, by_account: dict[int, dict[date, int]], months: list[date]
) -> list[AccountLine]:
    """One line per account that has a balance somewhere in the months."""
    accounts = session.scalars(
        select(Account).where(Account.id.in_(by_account)).order_by(Account.id)
    )
    lines = [
        AccountLine(account, carry_forward(by_account[account.id], months)) for account in accounts
    ]
    return [line for line in lines if any(balance is not None for balance in line.balances)]


def carry_forward(by_month: dict[date, int], months: list[date]) -> list[int | None]:
    """Balance per month; a month without transactions keeps the balance before it."""
    earlier = [month for month in by_month if months and month < months[0]]
    current = by_month[max(earlier)] if earlier else None
    balances: list[int | None] = []
    for month in months:
        current = by_month.get(month, current)
        balances.append(current)
    return balances


def closing_balances(session: Session, last_days: Subquery) -> dict[tuple[int, date], int]:
    """Final balance per (account, day) listed in the subquery."""
    balances = {
        key: last_in_chain(movements)
        for key, movements in day_movements(session, last_days).items()
    }
    return {key: balance for key, balance in balances.items() if balance is not None}


def day_movements(session: Session, last_days: Subquery) -> Movements:
    """(amount, balance after) of every transaction on the listed account days."""
    query = (
        select(
            Transaction.account_id,
            Transaction.booking_date,
            Transaction.amount_cents,
            Transaction.balance_after_cents,
        )
        .join(
            last_days,
            (Transaction.account_id == last_days.c.account_id)
            & (Transaction.booking_date == last_days.c.day),
        )
        .where(Transaction.balance_after_cents.is_not(None))
    )
    movements: Movements = defaultdict(list)
    for account_id, day, amount, balance in session.execute(query):
        if balance is not None:
            movements[(account_id, day)].append((amount, balance))
    return movements


def sum_known(balances: Iterable[int | None]) -> int | None:
    """Sum of the values that are not None; None if all are None."""
    known = [balance for balance in balances if balance is not None]
    return sum(known) if known else None
