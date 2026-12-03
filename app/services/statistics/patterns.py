"""Spending patterns of single transactions: per weekday and by size of the amount.

These look at individual transactions in the measured direction (gross, so refunds do
not lower them): "how much do I spend on Saturdays" and "how many small payments".
"""

from dataclasses import dataclass

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.db.models import Transaction
from app.db.queries import TransactionFilter, filter_conditions, sqlite_weekday
from app.services.statistics.common import Measure, in_direction, rounded_average

DAYS_PER_WEEK = 7
# Upper bounds (exclusive, in cents) of the amount ranges; the last range has no upper bound.
BIN_UPPER_BOUNDS = (500, 1000, 2500, 5000, 10000, 25000, 50000, 100000, 250000)


@dataclass(frozen=True)
class WeekdayTotal:
    """Total and count of the transactions on one ISO weekday (1 = Monday)."""

    weekday: int
    total: int
    count: int

    @property
    def average(self) -> int:
        """Average amount per transaction."""
        return rounded_average(self.total, self.count)


@dataclass(frozen=True)
class AmountBin:
    """Transactions whose size is at least `low` and below `high` (None: no upper bound)."""

    low: int
    high: int | None
    count: int
    total: int


def per_weekday(
    session: Session, search: TransactionFilter, measure: Measure
) -> list[WeekdayTotal]:
    """Monday to Sunday: total and count of the matching transactions."""
    day = sqlite_weekday()
    size = func.abs(Transaction.amount_cents)
    query = (
        select(day, func.sum(size), func.count(Transaction.id))
        .where(in_direction(measure), *filter_conditions(search))
        .group_by(day)
    )
    found = {
        iso_weekday(sqlite_day): (total, count)
        for sqlite_day, total, count in session.execute(query)
    }
    return [
        WeekdayTotal(weekday, *found.get(weekday, (0, 0)))
        for weekday in range(1, DAYS_PER_WEEK + 1)
    ]


def iso_weekday(sqlite_day: int) -> int:
    """SQLite numbers Sunday 0; ISO numbers it 7."""
    return sqlite_day or DAYS_PER_WEEK


def amount_histogram(
    session: Session, search: TransactionFilter, measure: Measure
) -> list[AmountBin]:
    """How many matching transactions fall in each amount range, and their total."""
    size = func.abs(Transaction.amount_cents)
    bin_number = case(
        *[(size < upper, number) for number, upper in enumerate(BIN_UPPER_BOUNDS)],
        else_=len(BIN_UPPER_BOUNDS),
    )
    query = (
        select(bin_number, func.count(Transaction.id), func.sum(size))
        .where(in_direction(measure), *filter_conditions(search))
        .group_by(bin_number)
    )
    found = {number: (count, total) for number, count, total in session.execute(query)}
    return [
        amount_bin(number, *found.get(number, (0, 0)))
        for number in range(len(BIN_UPPER_BOUNDS) + 1)
    ]


def amount_bin(number: int, count: int, total: int) -> AmountBin:
    """The range with this number and its figures."""
    low = BIN_UPPER_BOUNDS[number - 1] if number > 0 else 0
    high = BIN_UPPER_BOUNDS[number] if number < len(BIN_UPPER_BOUNDS) else None
    return AmountBin(low, high, count, total)
