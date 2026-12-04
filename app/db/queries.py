"""TransactionFilter: the one description of a search, and its translation to SQL.

The same filter is used by the transaction list, bulk labelling, export, statistics
and label rules. Add new filter options here, one small function per option.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from sqlalchemy import ColumnElement, Integer, Select, cast, exists, func, or_, select
from sqlalchemy.orm import aliased

from app.db.models import Label, Transaction, TransactionTag
from app.money import parse_amount

LIKE_ESCAPE = "\\"
DAYS_PER_WEEK = 7


class Direction(StrEnum):
    """Money coming in or going out."""

    IN = "in"
    OUT = "out"


@dataclass(frozen=True)
class TransactionFilter:
    """A search over transactions. Empty fields do not filter."""

    text: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    amount_min_cents: int | None = None
    amount_max_cents: int | None = None
    direction: Direction | None = None
    account_ids: tuple[int, ...] = ()
    labels_any: tuple[int, ...] = ()  # a main label also matches its sublabels
    labels_none: tuple[int, ...] = ()
    unlabeled: bool = False
    tags_any: tuple[int, ...] = ()
    tags_all: tuple[int, ...] = ()
    tags_none: tuple[int, ...] = ()
    transaction_types: tuple[str, ...] = ()
    include_transfers: bool = True
    transaction_ids: tuple[int, ...] = ()
    counterparty: str | None = None
    counterparty_account: str | None = None  # normalised, see importers.fields
    weekdays: tuple[int, ...] = ()  # ISO: 1 = Monday ... 7 = Sunday


Condition = ColumnElement[bool]


def filter_conditions(search: TransactionFilter) -> list[Condition]:
    """All WHERE conditions for the filter (an empty list matches everything)."""
    builders: list[Callable[[TransactionFilter], list[Condition]]] = [
        text_conditions,
        date_conditions,
        amount_conditions,
        direction_conditions,
        account_conditions,
        label_conditions,
        tag_conditions,
        type_conditions,
        transfer_conditions,
        id_conditions,
        counterparty_conditions,
        counterparty_account_conditions,
        weekday_conditions,
    ]
    return [condition for build in builders for condition in build(search)]


def text_conditions(search: TransactionFilter) -> list[Condition]:
    """Every word must occur in a text field (or equal the amount, for "51,48")."""
    words = (search.text or "").split()
    return [word_condition(word) for word in words]


def word_condition(word: str) -> Condition:
    """One search word: case-insensitive in name, description, notes or account number."""
    pattern = f"%{escape_like(word)}%"
    columns = (
        Transaction.counterparty_name,
        Transaction.description,
        Transaction.notes,
        Transaction.counterparty_account,
    )
    matches: list[Condition] = [column.ilike(pattern, escape=LIKE_ESCAPE) for column in columns]
    amount = amount_in_word(word)
    if amount is not None:
        matches.append(func.abs(Transaction.amount_cents) == amount)
    return or_(*matches)


def escape_like(text: str) -> str:
    """Make %, _ and the escape character match literally in a LIKE pattern."""
    for special in (LIKE_ESCAPE, "%", "_"):
        text = text.replace(special, LIKE_ESCAPE + special)
    return text


def amount_in_word(word: str) -> int | None:
    """The amount in cents if the word looks like one ("51,48"), otherwise None."""
    if "," not in word:
        return None
    try:
        return abs(parse_amount(word))
    except ValueError:
        return None


def date_conditions(search: TransactionFilter) -> list[Condition]:
    """Booking date within the (inclusive) period."""
    conditions = []
    if search.date_from is not None:
        conditions.append(Transaction.booking_date >= search.date_from)
    if search.date_to is not None:
        conditions.append(Transaction.booking_date <= search.date_to)
    return conditions


def amount_conditions(search: TransactionFilter) -> list[Condition]:
    """Absolute amount within the (inclusive) range."""
    absolute = func.abs(Transaction.amount_cents)
    conditions = []
    if search.amount_min_cents is not None:
        conditions.append(absolute >= search.amount_min_cents)
    if search.amount_max_cents is not None:
        conditions.append(absolute <= search.amount_max_cents)
    return conditions


def direction_conditions(search: TransactionFilter) -> list[Condition]:
    """Only incoming or only outgoing money."""
    if search.direction is Direction.IN:
        return [Transaction.amount_cents > 0]
    if search.direction is Direction.OUT:
        return [Transaction.amount_cents < 0]
    return []


def account_conditions(search: TransactionFilter) -> list[Condition]:
    """Only the chosen accounts."""
    if not search.account_ids:
        return []
    return [Transaction.account_id.in_(search.account_ids)]


def label_conditions(search: TransactionFilter) -> list[Condition]:
    """Has one of the labels (or their sublabels), none of them, or no label at all."""
    conditions = []
    if search.labels_any:
        conditions.append(has_label_among(search.labels_any))
    if search.labels_none:
        conditions.append(or_(Transaction.label_id.is_(None), ~has_label_among(search.labels_none)))
    if search.unlabeled:
        conditions.append(Transaction.label_id.is_(None))
    return conditions


def has_label_among(label_ids: tuple[int, ...]) -> Condition:
    """The label of the transaction is one of these labels or one of their sublabels.

    Its own alias of labels keeps the subquery independent of a query that joins labels.
    """
    sublabel = aliased(Label)
    sublabels = select(sublabel.id).where(sublabel.parent_id.in_(label_ids))
    return or_(Transaction.label_id.in_(label_ids), Transaction.label_id.in_(sublabels))


def tag_conditions(search: TransactionFilter) -> list[Condition]:
    """Has any / all / none of the given tags."""
    conditions = []
    if search.tags_any:
        conditions.append(has_tag_among(search.tags_any))
    conditions.extend(has_tag_among((tag_id,)) for tag_id in search.tags_all)
    if search.tags_none:
        conditions.append(~has_tag_among(search.tags_none))
    return conditions


def has_tag_among(tag_ids: tuple[int, ...]) -> Condition:
    """The transaction has one of these tags.

    The subquery uses its own alias of the link table, so it also works inside a query
    that joins the link table itself (totals per tag).
    """
    own_link = aliased(TransactionTag)
    link = select(own_link.transaction_id).where(
        own_link.transaction_id == Transaction.id, own_link.label_id.in_(tag_ids)
    )
    return exists(link)


def type_conditions(search: TransactionFilter) -> list[Condition]:
    """Only the chosen transaction types (ING "Mutatiesoort")."""
    if not search.transaction_types:
        return []
    return [Transaction.transaction_type.in_(search.transaction_types)]


def transfer_conditions(search: TransactionFilter) -> list[Condition]:
    """Leave out internal transfers when asked to."""
    if search.include_transfers:
        return []
    return [Transaction.is_internal_transfer.is_(False)]


def id_conditions(search: TransactionFilter) -> list[Condition]:
    """Only explicitly selected transactions."""
    if not search.transaction_ids:
        return []
    return [Transaction.id.in_(search.transaction_ids)]


def counterparty_conditions(search: TransactionFilter) -> list[Condition]:
    """Exactly this counterparty name."""
    if search.counterparty is None:
        return []
    return [Transaction.counterparty_name == search.counterparty]


def counterparty_account_conditions(search: TransactionFilter) -> list[Condition]:
    """Exactly this counterparty account number."""
    if search.counterparty_account is None:
        return []
    return [Transaction.counterparty_account == search.counterparty_account]


def weekday_conditions(search: TransactionFilter) -> list[Condition]:
    """Booked on one of the given ISO weekdays."""
    if not search.weekdays:
        return []
    sqlite_days = [weekday % DAYS_PER_WEEK for weekday in search.weekdays]  # SQLite: 0 = Sunday
    return [sqlite_weekday().in_(sqlite_days)]


def sqlite_weekday() -> ColumnElement[int]:
    """Day of the week of the booking date as SQLite numbers it: 0 = Sunday ... 6 = Saturday."""
    return cast(func.strftime("%w", Transaction.booking_date), Integer)


def matching_ids(search: TransactionFilter) -> Select[int]:
    """SELECT of the ids of all matching transactions (for bulk actions)."""
    return select(Transaction.id).where(*filter_conditions(search))
