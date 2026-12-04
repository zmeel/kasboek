"""Labels and tags: create, edit, merge and delete them, and give them to transactions.

A transaction has at most one label (its category) and any number of tags. Labels have
two levels: a main label and its sublabels. A main label counts its sublabels too, so the
totals of the main labels never overlap. Tags are free extra marks; they can overlap.
"""

import re
from dataclasses import dataclass, replace
from typing import Any, cast

from sqlalchemy import (
    ColumnElement,
    CursorResult,
    DateTime,
    Select,
    case,
    delete,
    false,
    func,
    literal,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.db.models import (
    DEFAULT_LABEL_COLOR,
    KIND_LABEL,
    KIND_TAG,
    LABEL_KINDS,
    Label,
    LabelRule,
    Transaction,
    TransactionTag,
    utc_now,
)
from app.db.queries import TransactionFilter, filter_conditions, matching_ids
from app.services.search_service import calculate_totals

MAX_NAME_LENGTH = 60
COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")
SOURCE_MANUAL = "manual"
SOURCE_BULK = "bulk"
LINK_COLUMNS = ["transaction_id", "label_id", "source", "created_at"]
KIND_NAMES = {KIND_LABEL: "label", KIND_TAG: "tag"}

ID_BATCH_SIZE = 5000  # ids per IN (...) list, well below SQLite's variable limit

Conditions = list[ColumnElement[bool]]
GroupKey = ColumnElement[int] | InstrumentedAttribute[int]


class LabelError(ValueError):
    """Invalid label input; the message is shown to the user."""


@dataclass(frozen=True)
class LabelInput:
    """The editable fields of a label or tag (the kind is fixed once created)."""

    name: str
    color: str = DEFAULT_LABEL_COLOR
    parent_id: int | None = None
    description: str | None = None
    kind: str = KIND_LABEL


@dataclass(frozen=True)
class LabelOverview:
    """A label or tag with its usage: for a main label including its sublabels."""

    label: Label
    transaction_count: int
    total_cents: int

    @property
    def path(self) -> str:
        """For example "Wonen / Huur"."""
        return self.label.path

    @property
    def is_sublabel(self) -> bool:
        """True for a label under a main label."""
        return self.label.parent_id is not None


@dataclass(frozen=True)
class LabelCounts:
    """How the transactions of a search relate to one label."""

    total: int
    with_this_label: int
    with_other_label: int

    @property
    def to_change(self) -> int:
        """Transactions that get the label (some of them lose another label)."""
        return self.total - self.with_this_label


@dataclass(frozen=True)
class DeletedLabels:
    """What "delete all labels" removed."""

    labels: int
    tags: int
    rules: int


def label_overviews(session: Session) -> list[LabelOverview]:
    """All labels as a tree: main labels by name, each followed by its sublabels."""
    labels = list(session.scalars(select(Label).where(Label.kind == KIND_LABEL)))
    totals = label_totals(session)
    return [LabelOverview(label, *totals.get(label.id, (0, 0))) for label in tree_order(labels)]


def tree_order(labels: list[Label]) -> list[Label]:
    """Main labels alphabetically, each directly followed by its sublabels."""
    by_parent: dict[int | None, list[Label]] = {}
    for label in sorted(labels, key=lambda label: label.name.lower()):
        by_parent.setdefault(label.parent_id, []).append(label)
    return [
        label for main in by_parent.get(None, []) for label in (main, *by_parent.get(main.id, []))
    ]


def label_totals(session: Session) -> dict[int, tuple[int, int]]:
    """Count and net sum per label; a main label includes its sublabels."""
    own = totals_per(session, Label.id)
    per_main_label = totals_per(session, func.coalesce(Label.parent_id, Label.id))
    return {**own, **per_main_label}


def totals_per(session: Session, key: GroupKey) -> dict[int, tuple[int, int]]:
    """Count and net sum of the labelled transactions, grouped by the key."""
    query = (
        select(key, func.count(Transaction.id), func.sum(Transaction.amount_cents))
        .join(Label, Label.id == Transaction.label_id)
        .group_by(key)
    )
    return {group: (count, total) for group, count, total in session.execute(query)}


def main_labels(overviews: list[LabelOverview]) -> list[LabelOverview]:
    """Only the main labels (the possible parents)."""
    return [item for item in overviews if not item.is_sublabel]


def tag_overviews(session: Session) -> list[LabelOverview]:
    """All tags by name, with the number and net sum of their transactions."""
    query = (
        select(
            Label, func.count(Transaction.id), func.coalesce(func.sum(Transaction.amount_cents), 0)
        )
        .where(Label.kind == KIND_TAG)
        .outerjoin(TransactionTag, TransactionTag.label_id == Label.id)
        .outerjoin(Transaction, Transaction.id == TransactionTag.transaction_id)
        .group_by(Label.id)
    )
    overviews = [LabelOverview(tag, count, total) for tag, count, total in session.execute(query)]
    return sorted(overviews, key=lambda overview: overview.label.name.lower())


def require_label(session: Session, label_id: int) -> Label:
    """The label or tag with this id; raises LabelError if it does not exist."""
    label = session.get(Label, label_id)
    if label is None:
        raise LabelError("Dit label bestaat niet (meer).")
    return label


def ensure_kind(label: Label, kind: str) -> Label:
    """The label itself if it is of this kind; raises LabelError otherwise."""
    if label.kind != kind:
        raise LabelError(
            f"'{label.name}' is een {KIND_NAMES[label.kind]}, geen {KIND_NAMES[kind]}."
        )
    return label


def find_label_by_name(session: Session, name: str) -> Label | None:
    """Label or tag with this name, ignoring case and extra spaces."""
    return session.scalar(select(Label).where(Label.name == clean_name(name)))


def create_label(session: Session, data: LabelInput) -> Label:
    """Validate and store a new label or tag."""
    label = Label(**validated_fields(session, data, label_id=None))
    session.add(label)
    session.commit()
    return label


def get_or_create_label(session: Session, name: str, kind: str = KIND_LABEL) -> Label:
    """Existing label (or tag, with kind) with this name, or a new one."""
    existing = find_label_by_name(session, name)
    if existing is None:
        return create_label(session, LabelInput(name=name, kind=kind))
    return ensure_kind(existing, kind)


def update_label(session: Session, label_id: int, data: LabelInput) -> Label:
    """Validate and save changes to a label (rename, color, parent, description)."""
    label = require_label(session, label_id)
    fields = validated_fields(session, replace(data, kind=label.kind), label_id)
    for field, value in fields.items():
        setattr(label, field, value)
    session.commit()
    return label


def delete_label(session: Session, label_id: int) -> None:
    """Delete a label or tag; transactions lose it and its sublabels become main labels."""
    require_label(session, label_id)
    session.execute(clear_label(Transaction.label_id == label_id))
    session.execute(delete(Label).where(Label.id == label_id))
    session.commit()


def delete_all_labels(session: Session) -> DeletedLabels:
    """Delete every label, tag and label rule; the transactions themselves stay."""
    deleted = DeletedLabels(
        labels=count_rows(session, select(Label.id).where(Label.kind == KIND_LABEL)),
        tags=count_rows(session, select(Label.id).where(Label.kind == KIND_TAG)),
        rules=count_rows(session, select(LabelRule.id)),
    )
    session.execute(clear_label(Transaction.label_id.is_not(None)))
    session.execute(delete(Label))  # tag links and rules go along (ON DELETE CASCADE)
    session.commit()
    return deleted


def count_rows(session: Session, query: Select[Any]) -> int:
    """Number of rows the query returns."""
    return session.scalar(select(func.count()).select_from(query.subquery())) or 0


def clear_label(*conditions: ColumnElement[bool]) -> Any:
    """UPDATE that removes the label (and its source) from the transactions."""
    return (
        update(Transaction)
        .where(*conditions)
        .values(label_id=None, label_source=None)
        .execution_options(synchronize_session=False)
    )


def merge_labels(session: Session, source_id: int, target_id: int) -> int:
    """Move everything from the source to the target, then delete the source.

    Both are labels or both are tags. Returns the number of transactions moved.
    """
    source = mergeable_source(session, source_id, target_id)
    if source.is_tag:
        moved = copy_tag_links(session, source_id, target_id)
    else:
        moved = move_label(session, source_id, target_id)
    session.execute(update(Label).where(Label.parent_id == source_id).values(parent_id=target_id))
    session.execute(
        update(LabelRule).where(LabelRule.label_id == source_id).values(label_id=target_id)
    )
    session.execute(delete(Label).where(Label.id == source_id))
    session.commit()
    return moved


def mergeable_source(session: Session, source_id: int, target_id: int) -> Label:
    """The source, if it can be merged into the target; raises LabelError otherwise."""
    if source_id == target_id:
        raise LabelError("Kies een ander label om mee samen te voegen.")
    source = require_label(session, source_id)
    target = require_label(session, target_id)
    if source.kind != target.kind:
        raise LabelError("Een label gaat alleen samen met een label, een tag met een tag.")
    if target.parent_id == source_id:
        raise LabelError("Je kunt een label niet samenvoegen met een eigen sublabel.")
    if target.parent_id is not None and has_sublabels(session, source_id):
        raise LabelError("Een label met sublabels kan alleen samengaan met een hoofdlabel.")
    return source


def has_sublabels(session: Session, label_id: int) -> bool:
    """True if any label has this label as its main label."""
    return session.scalar(select(Label.id).where(Label.parent_id == label_id).limit(1)) is not None


def move_label(session: Session, source_id: int, target_id: int) -> int:
    """Give every transaction with the source label the target label."""
    statement = (
        update(Transaction)
        .where(Transaction.label_id == source_id)
        .values(label_id=target_id)
        .execution_options(synchronize_session=False)
    )
    return cast(CursorResult[Any], session.execute(statement)).rowcount


def copy_tag_links(session: Session, source_id: int, target_id: int) -> int:
    """Give every transaction of the source tag also the target tag."""
    rows = select(
        TransactionTag.transaction_id,
        literal(target_id),
        TransactionTag.source,
        TransactionTag.created_at,
    ).where(TransactionTag.label_id == source_id)
    statement = (
        sqlite_insert(TransactionTag).from_select(LINK_COLUMNS, rows).on_conflict_do_nothing()
    )
    return cast(CursorResult[Any], session.execute(statement)).rowcount


def set_transaction_label(session: Session, transaction_id: int, label_id: int | None) -> None:
    """Give one transaction this label (replacing its old one), or no label with None."""
    if label_id is not None:
        ensure_kind(require_label(session, label_id), KIND_LABEL)
    session.execute(
        update(Transaction)
        .where(Transaction.id == transaction_id)
        .values(label_id=label_id, label_source=SOURCE_MANUAL if label_id else None)
        .execution_options(synchronize_session=False)
    )
    session.commit()


def add_tag_to_transaction(session: Session, transaction_id: int, tag_id: int) -> None:
    """Attach a tag to one transaction (nothing happens if it is already there)."""
    ensure_kind(require_label(session, tag_id), KIND_TAG)
    statement = (
        sqlite_insert(TransactionTag)
        .values(
            transaction_id=transaction_id,
            label_id=tag_id,
            source=SOURCE_MANUAL,
            created_at=utc_now(),
        )
        .on_conflict_do_nothing()
    )
    session.execute(statement)
    session.commit()


def remove_tag_from_transaction(session: Session, transaction_id: int, tag_id: int) -> None:
    """Detach a tag from one transaction."""
    session.execute(
        delete(TransactionTag).where(
            TransactionTag.transaction_id == transaction_id, TransactionTag.label_id == tag_id
        )
    )
    session.commit()


def bulk_set_label(session: Session, search: TransactionFilter, label_id: int) -> int:
    """Give every matching transaction the label, replacing its old one. Returns how many."""
    ensure_kind(require_label(session, label_id), KIND_LABEL)
    changed = set_label_where(session, filter_conditions(search), label_id, SOURCE_BULK)
    session.commit()
    return changed


def set_label_where(
    session: Session,
    conditions: Conditions,
    label_id: int,
    source: str,
    only_unlabeled: bool = False,
) -> int:
    """Set the label on the transactions meeting the conditions (without commit).

    Transactions that already have this label are left alone; with only_unlabeled also
    those with another label. Returns how many got the label.
    """
    label = Transaction.label_id
    fits = label.is_(None) if only_unlabeled else or_(label.is_(None), label != label_id)
    statement = (
        update(Transaction)
        .where(fits, *conditions)
        .values(label_id=label_id, label_source=source)
        .execution_options(synchronize_session=False)
    )
    return cast(CursorResult[Any], session.execute(statement)).rowcount


def bulk_clear_label(session: Session, search: TransactionFilter) -> int:
    """Remove the label from every matching transaction. Returns how many lost one."""
    statement = clear_label(Transaction.label_id.is_not(None), *filter_conditions(search))
    removed = cast(CursorResult[Any], session.execute(statement)).rowcount
    session.commit()
    return removed


def label_counts(session: Session, search: TransactionFilter, label_id: int | None) -> LabelCounts:
    """How many matching transactions have this label, and how many another label.

    With label_id None (a label that does not exist yet) every label is another label.
    """
    this_label = Transaction.label_id == label_id if label_id is not None else false()
    other_label = Transaction.label_id.is_not(None) & ~this_label
    query = select(
        func.count(Transaction.id),
        func.coalesce(func.sum(case((this_label, 1), else_=0)), 0),
        func.coalesce(func.sum(case((other_label, 1), else_=0)), 0),
    ).where(*filter_conditions(search))
    total, with_this, with_other = session.execute(query).one()
    return LabelCounts(total, with_this, with_other)


def bulk_add_tags(session: Session, search: TransactionFilter, tag_ids: list[int]) -> int:
    """Give every matching transaction all tags. Returns the most that got one tag.

    The matching transactions are fixed first: adding the first tag must not change
    which transactions get the next one (for example with a "without tag" filter).
    """
    for tag_id in tag_ids:
        ensure_kind(require_label(session, tag_id), KIND_TAG)
    targets = fixed_targets(session, search, len(tag_ids))
    added = [
        sum(
            add_tag_where(session, filter_conditions(target), tag_id, SOURCE_BULK)
            for target in targets
        )
        for tag_id in tag_ids
    ]
    session.commit()
    return max(added, default=0)


def add_tag_where(session: Session, conditions: Conditions, tag_id: int, source: str) -> int:
    """Link the tag to every transaction meeting the conditions (without commit).

    Transactions that already have the tag keep their link. Returns how many got it.
    """
    rows = select(
        Transaction.id,
        literal(tag_id),
        literal(source),
        literal(utc_now(), DateTime()),
    ).where(true(), *conditions)  # SQLite needs a WHERE before ON CONFLICT
    statement = (
        sqlite_insert(TransactionTag).from_select(LINK_COLUMNS, rows).on_conflict_do_nothing()
    )
    return cast(CursorResult[Any], session.execute(statement)).rowcount


def bulk_remove_tags(session: Session, search: TransactionFilter, tag_ids: list[int]) -> int:
    """Remove all tags from every matching transaction. Returns the most that lost one."""
    targets = fixed_targets(session, search, len(tag_ids))
    removed = [
        sum(remove_tag_where(session, target, tag_id) for target in targets) for tag_id in tag_ids
    ]
    session.commit()
    return max(removed, default=0)


def fixed_targets(
    session: Session, search: TransactionFilter, tag_count: int
) -> list[TransactionFilter]:
    """The search itself for one tag; otherwise its current matches, as id batches."""
    if tag_count <= 1:
        return [search]
    ids = list(session.scalars(matching_ids(search)))
    return [
        TransactionFilter(transaction_ids=tuple(ids[start : start + ID_BATCH_SIZE]))
        for start in range(0, len(ids), ID_BATCH_SIZE)
    ]


def remove_tag_where(session: Session, search: TransactionFilter, tag_id: int) -> int:
    """Remove the tag from every matching transaction (without commit)."""
    statement = delete(TransactionTag).where(
        TransactionTag.label_id == tag_id,
        TransactionTag.transaction_id.in_(matching_ids(search)),
    )
    return cast(CursorResult[Any], session.execute(statement)).rowcount


def count_having_tag(session: Session, search: TransactionFilter, tag_id: int) -> int:
    """How many matching transactions already have the tag."""
    with_tag = replace(search, tags_all=(*search.tags_all, tag_id))
    return calculate_totals(session, with_tag).count


def validated_fields(session: Session, data: LabelInput, label_id: int | None) -> dict[str, Any]:
    """Checked and cleaned fields; raises LabelError with a Dutch message."""
    name = clean_name(data.name)
    ensure_name_is_valid(session, name, label_id)
    if not COLOR_PATTERN.fullmatch(data.color):
        raise LabelError("Kies een geldige kleur.")
    if data.kind not in LABEL_KINDS:
        raise LabelError("Kies label of tag.")
    ensure_valid_parent(session, data, label_id)
    return {
        "name": name,
        "kind": data.kind,
        "color": data.color.lower(),
        "parent_id": data.parent_id,
        "description": clean_name(data.description or "") or None,
    }


def clean_name(name: str) -> str:
    """Trim and collapse whitespace."""
    return " ".join(name.split())


def ensure_name_is_valid(session: Session, name: str, label_id: int | None) -> None:
    """The name is present, not too long, and not used by another label or tag."""
    if not name:
        raise LabelError("Geef het label een naam.")
    if len(name) > MAX_NAME_LENGTH:
        raise LabelError(f"Een naam mag maximaal {MAX_NAME_LENGTH} tekens hebben.")
    existing = find_label_by_name(session, name)
    if existing is not None and existing.id != label_id:
        raise LabelError(f"Er bestaat al een {KIND_NAMES[existing.kind]} '{existing.name}'.")


def ensure_valid_parent(session: Session, data: LabelInput, label_id: int | None) -> None:
    """Only a label can have a main label: another label that is not a sublabel itself."""
    if data.parent_id is None:
        return
    if data.kind == KIND_TAG:
        raise LabelError("Een tag valt nooit onder een label.")
    parent = require_label(session, data.parent_id)
    if parent.id == label_id:
        raise LabelError("Een label kan niet onder zichzelf vallen.")
    if parent.is_tag or parent.parent_id is not None:
        raise LabelError("Kies als hoofdlabel een label dat zelf geen sublabel is.")
    if label_id is not None and has_sublabels(session, label_id):
        raise LabelError("Dit label heeft zelf sublabels en kan daarom geen sublabel worden.")
