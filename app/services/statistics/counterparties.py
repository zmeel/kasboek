"""Statistics per counterparty, and recurring payments (subscriptions, fixed costs)."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from statistics import median_low

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.db.models import Transaction
from app.db.queries import TransactionFilter, filter_conditions
from app.services.statistics.common import Measure, booking_month, measured_sum, rounded_average

MAX_COUNTERPARTIES = 100
MIN_RECURRING_MONTHS = 3
SIMILAR_FRACTION = 10  # within 1/10 (10%) of the typical amount ...
SIMILAR_MINIMUM_CENTS = 100  # ... or within one euro, whichever is larger


@dataclass(frozen=True)
class CounterpartyStats:
    """Measured total, count and first/last date of one counterparty."""

    name: str
    total: int
    count: int
    first_date: date
    last_date: date

    @property
    def average(self) -> int:
        """Average amount per transaction."""
        return rounded_average(self.total, self.count)


@dataclass(frozen=True)
class CounterpartyList:
    """The largest counterparties and how many there are in total."""

    items: list[CounterpartyStats]
    total_count: int


@dataclass(frozen=True)
class Recurring:
    """A counterparty that was paid (or paid us) a similar amount in several months."""

    name: str
    typical_amount: int
    months: list[date]

    @property
    def first_month(self) -> date:
        """First month with a similar amount."""
        return self.months[0]

    @property
    def last_month(self) -> date:
        """Most recent month with a similar amount."""
        return self.months[-1]


def per_counterparty(
    session: Session, search: TransactionFilter, measure: Measure
) -> CounterpartyList:
    """Counterparties with a positive measured total, largest first."""
    items = [
        CounterpartyStats(name or "", total_cents, count, first, last)
        for name, total_cents, count, first, last in session.execute(
            counterparty_query(search, measure)
        )
    ]
    return CounterpartyList(items[:MAX_COUNTERPARTIES], len(items))


def counterparty_query(
    search: TransactionFilter, measure: Measure
) -> Select[str | None, int, int, date, date]:
    """Name, total, count, first and last date per counterparty with a positive total."""
    total = measured_sum(measure)
    return (
        select(
            Transaction.counterparty_name,
            total,
            func.count(Transaction.id),
            func.min(Transaction.booking_date),
            func.max(Transaction.booking_date),
        )
        .where(Transaction.counterparty_name.is_not(None), *filter_conditions(search))
        .group_by(Transaction.counterparty_name)
        .having(total > 0)
        .order_by(total.desc(), Transaction.counterparty_name)
    )


def recurring_payments(
    session: Session, search: TransactionFilter, measure: Measure
) -> list[Recurring]:
    """Counterparties with a similar monthly amount in at least three months (and in at
    least half of the months they occur in), largest first."""
    found = [
        recurring
        for name, by_month in monthly_amounts(session, search, measure).items()
        if (recurring := as_recurring(name, by_month)) is not None
    ]
    return sorted(found, key=lambda item: (-item.typical_amount, item.name.lower()))


def monthly_amounts(
    session: Session, search: TransactionFilter, measure: Measure
) -> dict[str, dict[date, int]]:
    """Per counterparty the positive measured amount of every month."""
    month = booking_month()
    total = measured_sum(measure)
    query = (
        select(Transaction.counterparty_name, month, total)
        .where(Transaction.counterparty_name.is_not(None), *filter_conditions(search))
        .group_by(Transaction.counterparty_name, month)
        .having(total > 0)
    )
    amounts: dict[str, dict[date, int]] = defaultdict(dict)
    for name, month_text, value in session.execute(query):
        amounts[name or ""][date.fromisoformat(month_text)] = value
    return amounts


def as_recurring(name: str, by_month: dict[date, int]) -> Recurring | None:
    """The counterparty as a recurring item, or None if it is not one."""
    if len(by_month) < MIN_RECURRING_MONTHS:
        return None
    typical = median_low(by_month.values())
    similar = sorted(month for month, value in by_month.items() if is_similar(value, typical))
    if len(similar) < MIN_RECURRING_MONTHS or len(similar) * 2 < len(by_month):
        return None  # too few, or mostly irregular amounts (like groceries)
    return Recurring(name, typical, similar)


def is_similar(value: int, typical: int) -> bool:
    """True if the amount is close to the typical amount."""
    margin = max(typical // SIMILAR_FRACTION, SIMILAR_MINIMUM_CENTS)
    return abs(value - typical) <= margin
