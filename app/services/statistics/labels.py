"""Statistics per label: per month (labels x months) and the distribution over labels.

Transactions without a label appear as one group "Zonder label" (label None). That group
mixes everything, so it only counts money in the measured direction (salary is not a
negative expense). A transaction with several labels counts for each of them, so label
totals can overlap.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Label, Transaction, TransactionLabel
from app.db.queries import TransactionFilter, filter_conditions, has_label_among
from app.services.statistics.common import (
    Measure,
    booking_month,
    direction_sum,
    in_direction,
    measured_sum,
    month_index,
    several_labels_count,
    share,
    total_of,
)

NO_LABEL_NAME = "Zonder label"


@dataclass(frozen=True)
class LabelMonths:
    """Measured amounts of one label (or of unlabelled transactions) per month."""

    label: Label | None
    values: list[int]

    @property
    def name(self) -> str:
        """Label name, or "Zonder label"."""
        return self.label.name if self.label else NO_LABEL_NAME

    @property
    def total(self) -> int:
        """Sum over all months."""
        return sum(self.values)


@dataclass(frozen=True)
class LabelsPerMonth:
    """Every label with a positive total, largest first, plus the overlap count."""

    months: list[date]
    rows: list[LabelMonths]
    overlap: int

    @property
    def month_totals(self) -> list[int]:
        """Sum per month over the rows (counts overlapping transactions more than once)."""
        return [sum(row.values[index] for row in self.rows) for index in range(len(self.months))]


@dataclass(frozen=True)
class LabelShare:
    """One label's part of the measured total."""

    label: Label | None
    value: int
    count: int
    share: Decimal | None

    @property
    def name(self) -> str:
        """Label name, or "Zonder label"."""
        return self.label.name if self.label else NO_LABEL_NAME


@dataclass(frozen=True)
class Distribution:
    """How the measured total is divided over labels."""

    items: list[LabelShare]
    total: int
    overlap: int


def labels_per_month(
    session: Session, search: TransactionFilter, measure: Measure, months: list[date]
) -> LabelsPerMonth:
    """Labels x months table of the matching transactions."""
    rows = labelled_months(session, search, measure, months)
    rows.append(LabelMonths(None, unlabelled_months(session, search, measure, months)))
    positive = [row for row in rows if row.total > 0]
    positive.sort(key=lambda row: (-row.total, row.name.lower()))
    return LabelsPerMonth(months, positive, several_labels_count(session, search))


def labelled_months(
    session: Session, search: TransactionFilter, measure: Measure, months: list[date]
) -> list[LabelMonths]:
    """One row per label that has matching transactions."""
    month = booking_month()
    query = (
        select(Label, month, measured_sum(measure))
        .join(TransactionLabel, TransactionLabel.label_id == Label.id)
        .join(Transaction, Transaction.id == TransactionLabel.transaction_id)
        .where(*filter_conditions(search))
        .group_by(Label.id, month)
    )
    positions = month_index(months)
    rows: dict[int, LabelMonths] = {}
    for label, month_text, value in session.execute(query):
        row = rows.setdefault(label.id, LabelMonths(label, [0] * len(months)))
        row.values[positions[date.fromisoformat(month_text)]] = value
    return list(rows.values())


def unlabelled_months(
    session: Session, search: TransactionFilter, measure: Measure, months: list[date]
) -> list[int]:
    """Measured amount per month of matching transactions without any label."""
    month = booking_month()
    query = (
        select(month, direction_sum(measure))
        .where(~has_label_among(()), *filter_conditions(search))
        .group_by(month)
    )
    found = {date.fromisoformat(key): value for key, value in session.execute(query)}
    return [found.get(month_start, 0) for month_start in months]


def label_distribution(
    session: Session, search: TransactionFilter, measure: Measure
) -> Distribution:
    """Measured amount per label (largest first) and its share of the total."""
    total = total_of(session, search, measure)
    items = [
        *labelled_shares(session, search, measure, total),
        unlabelled_share(session, search, measure, total),
    ]
    positive = sorted((item for item in items if item.value > 0), key=lambda item: -item.value)
    return Distribution(positive, total, several_labels_count(session, search))


def labelled_shares(
    session: Session, search: TransactionFilter, measure: Measure, total: int
) -> list[LabelShare]:
    """Amount and count per label."""
    query = (
        select(Label, measured_sum(measure), func.count(Transaction.id))
        .join(TransactionLabel, TransactionLabel.label_id == Label.id)
        .join(Transaction, Transaction.id == TransactionLabel.transaction_id)
        .where(*filter_conditions(search))
        .group_by(Label.id)
    )
    return [
        LabelShare(label, value, count, share(value, total))
        for label, value, count in session.execute(query)
    ]


def unlabelled_share(
    session: Session, search: TransactionFilter, measure: Measure, total: int
) -> LabelShare:
    """Amount and count of matching transactions without a label."""
    query = select(direction_sum(measure), func.count(Transaction.id)).where(
        ~has_label_among(()), in_direction(measure), *filter_conditions(search)
    )
    value, count = session.execute(query).one()
    return LabelShare(None, value, count, share(value, total))
