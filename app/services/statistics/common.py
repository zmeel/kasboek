"""Building blocks shared by the statistics: what to measure and over which rows."""

from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.orm import Session

from app.db.models import Transaction, TransactionLabel
from app.db.queries import TransactionFilter, filter_conditions
from app.services.period import Period

PERCENT = Decimal(100)
ONE_DECIMAL = Decimal("0.1")


class Measure(StrEnum):
    """Which money the statistics look at; the values are URL parameter values."""

    EXPENSES = "uitgaven"
    INCOME = "inkomsten"

    @property
    def sign(self) -> int:
        """Multiplier that makes the measured money positive."""
        return -1 if self is Measure.EXPENSES else 1


MEASURE_NAMES = {Measure.EXPENSES: "Uitgaven", Measure.INCOME: "Inkomsten"}


def parse_measure(text: str) -> Measure:
    """The chosen measure; expenses when empty or unknown."""
    try:
        return Measure(text)
    except ValueError:
        return Measure.EXPENSES


def in_period(search: TransactionFilter, period: Period) -> TransactionFilter:
    """The search limited to the period, without internal transfers."""
    return replace(search, date_from=period.start, date_to=period.end, include_transfers=False)


def all_dates(search: TransactionFilter) -> TransactionFilter:
    """The search over all dates, without internal transfers."""
    return replace(search, date_from=None, date_to=None, include_transfers=False)


def measured_sum(measure: Measure) -> ColumnElement[int]:
    """Net SUM of the amounts, positive in the measured direction (0 when empty)."""
    return func.coalesce(func.sum(Transaction.amount_cents * measure.sign), 0)


def in_direction(measure: Measure) -> ColumnElement[bool]:
    """Only transactions in the measured direction (for per-transaction statistics)."""
    if measure is Measure.EXPENSES:
        return Transaction.amount_cents < 0
    return Transaction.amount_cents > 0


def booking_month() -> ColumnElement[str]:
    """First day of the booking month as ISO text, for GROUP BY."""
    return func.strftime("%Y-%m-01", Transaction.booking_date)


def selection_sum(search: TransactionFilter, measure: Measure) -> ColumnElement[int]:
    """SUM for a whole selection (not per group).

    About labels: net, like label totals. Otherwise only money in the measured direction,
    as on the overview: salary is not a negative expense.
    """
    if search.labels_any or search.labels_all:
        return measured_sum(measure)
    return direction_sum(measure)


def direction_sum(measure: Measure) -> ColumnElement[int]:
    """SUM of only the money in the measured direction (gross), positive."""
    in_measured_direction = case(
        (in_direction(measure), Transaction.amount_cents * measure.sign), else_=0
    )
    return func.coalesce(func.sum(in_measured_direction), 0)


def total_of(session: Session, search: TransactionFilter, measure: Measure) -> int:
    """Total of the whole selection (see selection_sum)."""
    query = select(selection_sum(search, measure)).where(*filter_conditions(search))
    return session.scalar(query) or 0


def data_months(session: Session) -> tuple[date, date] | None:
    """First and last month with any transaction, or None without transactions."""
    query = select(func.min(Transaction.booking_date), func.max(Transaction.booking_date))
    first, last = session.execute(query).one()
    if first is None or last is None:
        return None
    return first.replace(day=1), last.replace(day=1)


def several_labels_count(
    session: Session, search: TransactionFilter, label_ids: list[int] | None = None
) -> int:
    """Matching transactions with more than one label (of the given labels, if given)."""
    links = select(TransactionLabel.transaction_id)
    if label_ids is not None:
        links = links.where(TransactionLabel.label_id.in_(label_ids))
    several = links.group_by(TransactionLabel.transaction_id).having(func.count() > 1)
    query = select(func.count(Transaction.id)).where(
        Transaction.id.in_(several), *filter_conditions(search)
    )
    return session.scalar(query) or 0


def share(part: int, whole: int) -> Decimal | None:
    """Part as a percentage of the whole, one decimal; None if the whole is not positive."""
    if whole <= 0:
        return None
    return (Decimal(part) / Decimal(whole) * PERCENT).quantize(ONE_DECIMAL, ROUND_HALF_UP)


def rounded_average(total: int, count: int) -> int:
    """Average in whole cents, rounded half up; 0 for no items."""
    if count == 0:
        return 0
    return int((Decimal(total) / Decimal(count)).quantize(Decimal(1), ROUND_HALF_UP))


def month_index(months: list[date]) -> dict[date, int]:
    """Position of every month in the list."""
    return {month: index for index, month in enumerate(months)}
