"""Statistics over time: the monthly trend with a moving average and a year comparison."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.queries import TransactionFilter, filter_conditions
from app.services.statistics.common import Measure, booking_month, data_months, selection_sum

MOVING_AVERAGE_MONTHS = 3
MONTHS_PER_YEAR = 12
MAX_YEARS = 7  # one colour per year in the chart palette


@dataclass(frozen=True)
class Trend:
    """Measured amount per month and the moving average over the last months."""

    months: list[date]
    values: list[int]
    averages: list[int | None]


@dataclass(frozen=True)
class YearValues:
    """Amount per calendar month (January first) of one year; None outside the data."""

    year: int
    values: list[int | None]

    @property
    def total(self) -> int:
        """Sum over the months with data."""
        return sum(value for value in self.values if value is not None)


def monthly_trend(
    session: Session, search: TransactionFilter, measure: Measure, months: list[date]
) -> Trend:
    """Amount per month of the matching transactions, with a 3-month moving average."""
    month = booking_month()
    total = selection_sum(search, measure)
    query = select(month, total).where(*filter_conditions(search)).group_by(month)
    found = {date.fromisoformat(key): value for key, value in session.execute(query)}
    values = [found.get(month_start, 0) for month_start in months]
    return Trend(months, values, moving_average(values, MOVING_AVERAGE_MONTHS))


def moving_average(values: list[int], window: int) -> list[int | None]:
    """Average of each value and the ones before it; None until the window is full."""
    averages: list[int | None] = []
    for index in range(len(values)):
        if index + 1 < window:
            averages.append(None)
            continue
        recent = values[index + 1 - window : index + 1]
        averages.append(int((Decimal(sum(recent)) / window).quantize(Decimal(1), ROUND_HALF_UP)))
    return averages


def year_comparison(
    session: Session, search: TransactionFilter, measure: Measure
) -> list[YearValues]:
    """Per year (the most recent ones, oldest first) the amount per calendar month."""
    found = year_month_amounts(session, search, measure)
    data_range = data_months(session)
    if data_range is None:
        return []
    first_year, last_year = data_range[0].year, data_range[1].year
    years = range(max(first_year, last_year - MAX_YEARS + 1), last_year + 1)
    return [YearValues(year, year_values(year, found, data_range)) for year in years]


def year_month_amounts(
    session: Session, search: TransactionFilter, measure: Measure
) -> dict[date, int]:
    """Amount per month (first day) over all matching transactions."""
    month = booking_month()
    total = selection_sum(search, measure)
    query = select(month, total).where(*filter_conditions(search)).group_by(month)
    return {date.fromisoformat(key): value for key, value in session.execute(query)}


def year_values(
    year: int, found: dict[date, int], data_range: tuple[date, date]
) -> list[int | None]:
    """The twelve months of the year: the amount, 0 without matches, None outside the data."""
    first, last = data_range
    values: list[int | None] = []
    for number in range(1, MONTHS_PER_YEAR + 1):
        month = date(year, number, 1)
        values.append(found.get(month, 0) if first <= month <= last else None)
    return values
