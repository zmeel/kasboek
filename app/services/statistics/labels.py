"""Statistics per label: per month (labels x months) and the distribution over labels.

Every transaction has at most one label, so the groups never overlap: together they make
the total. The groups are the main labels, each including its sublabels. When the search
asks for exactly one main label that has sublabels, the groups are those sublabels plus
the main label itself ("<name> (overig)": transactions with only the main label).

Transactions without a label appear as one group "Zonder label" (label None). That group
mixes everything, so it only counts money in the measured direction (salary is not a
negative expense).
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session, aliased

from app.db.models import Label, Transaction
from app.db.queries import TransactionFilter, filter_conditions
from app.services.statistics.common import (
    Measure,
    booking_month,
    direction_sum,
    in_direction,
    measured_sum,
    month_index,
    share,
    total_of,
)

NO_LABEL_NAME = "Zonder label"
OWN_PART_SUFFIX = " (overig)"
NOT_LABELLED = Transaction.label_id.is_(None)


@dataclass(frozen=True)
class LabelGroup:
    """A main label with its sublabels, a single label, or no label (label None)."""

    label: Label | None
    own_only: bool = False  # only the main label itself, without its sublabels

    @property
    def name(self) -> str:
        """Label name, "<name> (overig)" or "Zonder label"."""
        if self.label is None:
            return NO_LABEL_NAME
        return self.label.name + OWN_PART_SUFFIX if self.own_only else self.label.name


@dataclass(frozen=True)
class LabelMonths:
    """Measured amounts of one label group per month."""

    group: LabelGroup
    values: list[int]

    @property
    def label(self) -> Label | None:
        """The label of the group (None for "Zonder label")."""
        return self.group.label

    @property
    def name(self) -> str:
        """Name of the group."""
        return self.group.name

    @property
    def total(self) -> int:
        """Sum over all months."""
        return sum(self.values)


@dataclass(frozen=True)
class LabelsPerMonth:
    """Every label group with a positive total, largest first."""

    months: list[date]
    rows: list[LabelMonths]

    @property
    def month_totals(self) -> list[int]:
        """Sum per month over the rows."""
        return [sum(row.values[index] for row in self.rows) for index in range(len(self.months))]


@dataclass(frozen=True)
class LabelShare:
    """One label group's part of the measured total."""

    group: LabelGroup
    value: int
    count: int
    share: Decimal | None

    @property
    def label(self) -> Label | None:
        """The label of the group (None for "Zonder label")."""
        return self.group.label

    @property
    def name(self) -> str:
        """Name of the group."""
        return self.group.name


@dataclass(frozen=True)
class Distribution:
    """How the measured total is divided over label groups."""

    items: list[LabelShare]
    total: int


@dataclass(frozen=True)
class Grouping:
    """What to group the labelled transactions by."""

    key: ColumnElement[int] | InstrumentedAttribute[int]
    split_label_id: int | None  # the main label shown per sublabel, if any

    def group(self, label: Label) -> LabelGroup:
        """The group of a label found under the key."""
        return LabelGroup(label, own_only=label.id == self.split_label_id)


def grouping(session: Session, search: TransactionFilter) -> Grouping:
    """Per sublabel for a search on one main label with sublabels; per main label otherwise."""
    if len(search.labels_any) == 1:
        label = session.get(Label, search.labels_any[0])
        if label is not None and label.parent_id is None and label.children:
            return Grouping(Label.id, label.id)
    return Grouping(func.coalesce(Label.parent_id, Label.id), None)


def labels_per_month(
    session: Session, search: TransactionFilter, measure: Measure, months: list[date]
) -> LabelsPerMonth:
    """Label groups x months table of the matching transactions."""
    rows = labelled_months(session, search, measure, months)
    rows.append(LabelMonths(LabelGroup(None), unlabelled_months(session, search, measure, months)))
    positive = [row for row in rows if row.total > 0]
    positive.sort(key=lambda row: (-row.total, row.name.lower()))
    return LabelsPerMonth(months, positive)


def labelled_months(
    session: Session, search: TransactionFilter, measure: Measure, months: list[date]
) -> list[LabelMonths]:
    """One row per label group that has matching transactions."""
    by = grouping(session, search)
    month = booking_month()
    query = (
        per_group(by, month, measured_sum(measure))
        .where(*filter_conditions(search))
        .group_by(month)
    )
    positions = month_index(months)
    rows: dict[int, LabelMonths] = {}
    for label, month_text, value in session.execute(query):
        row = rows.setdefault(label.id, LabelMonths(by.group(label), [0] * len(months)))
        row.values[positions[date.fromisoformat(month_text)]] = value
    return list(rows.values())


def per_group(by: Grouping, *columns: ColumnElement[Any]) -> Select[Any]:
    """SELECT of the group label and the columns over the labelled transactions."""
    group_label = aliased(Label)
    return (
        select(group_label, *columns)
        .select_from(Transaction)
        .join(Label, Label.id == Transaction.label_id)
        .join(group_label, group_label.id == by.key)
        .group_by(group_label.id)
    )


def unlabelled_months(
    session: Session, search: TransactionFilter, measure: Measure, months: list[date]
) -> list[int]:
    """Measured amount per month of matching transactions without a label."""
    month = booking_month()
    query = (
        select(month, direction_sum(measure))
        .where(NOT_LABELLED, *filter_conditions(search))
        .group_by(month)
    )
    found = {date.fromisoformat(key): value for key, value in session.execute(query)}
    return [found.get(month_start, 0) for month_start in months]


def label_distribution(
    session: Session, search: TransactionFilter, measure: Measure
) -> Distribution:
    """Measured amount per label group (largest first) and its share of the total."""
    total = total_of(session, search, measure)
    items = [
        *labelled_shares(session, search, measure, total),
        unlabelled_share(session, search, measure, total),
    ]
    positive = sorted((item for item in items if item.value > 0), key=lambda item: -item.value)
    return Distribution(positive, total)


def labelled_shares(
    session: Session, search: TransactionFilter, measure: Measure, total: int
) -> list[LabelShare]:
    """Amount and count per label group."""
    by = grouping(session, search)
    query = per_group(by, measured_sum(measure), func.count(Transaction.id)).where(
        *filter_conditions(search)
    )
    return [
        LabelShare(by.group(label), value, count, share(value, total))
        for label, value, count in session.execute(query)
    ]


def unlabelled_share(
    session: Session, search: TransactionFilter, measure: Measure, total: int
) -> LabelShare:
    """Amount and count of matching transactions without a label."""
    query = select(direction_sum(measure), func.count(Transaction.id)).where(
        NOT_LABELLED, in_direction(measure), *filter_conditions(search)
    )
    value, count = session.execute(query).one()
    return LabelShare(LabelGroup(None), value, count, share(value, total))
