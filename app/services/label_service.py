"""Labels: create, edit, merge and delete them, and attach them to transactions."""

import re
from dataclasses import dataclass, replace
from typing import Any, cast

from sqlalchemy import (
    ColumnElement,
    CursorResult,
    DateTime,
    delete,
    func,
    literal,
    select,
    true,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.db.models import (
    DEFAULT_LABEL_COLOR,
    Label,
    LabelRule,
    Transaction,
    TransactionLabel,
    utc_now,
)
from app.db.queries import TransactionFilter, filter_conditions, matching_ids
from app.services.search_service import calculate_totals

MAX_NAME_LENGTH = 60
PATH_SEPARATOR = " / "
COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")
SOURCE_MANUAL = "manual"
SOURCE_BULK = "bulk"
LINK_COLUMNS = ["transaction_id", "label_id", "source", "created_at"]

ID_BATCH_SIZE = 5000  # ids per IN (...) list, well below SQLite's variable limit


class LabelError(ValueError):
    """Invalid label input; the message is shown to the user."""


@dataclass(frozen=True)
class LabelInput:
    """The editable fields of a label."""

    name: str
    color: str = DEFAULT_LABEL_COLOR
    parent_id: int | None = None
    description: str | None = None


@dataclass(frozen=True)
class LabelOverview:
    """A label with its full path, usage count and net total."""

    label: Label
    path: str
    transaction_count: int
    total_cents: int


def label_overviews(session: Session) -> list[LabelOverview]:
    """All labels sorted by path, with the number and net sum of their transactions."""
    query = (
        select(
            Label, func.count(Transaction.id), func.coalesce(func.sum(Transaction.amount_cents), 0)
        )
        .outerjoin(TransactionLabel, TransactionLabel.label_id == Label.id)
        .outerjoin(Transaction, Transaction.id == TransactionLabel.transaction_id)
        .group_by(Label.id)
    )
    rows = session.execute(query).all()
    paths = label_paths([label for label, _, _ in rows])
    overviews = [
        LabelOverview(label, paths[label.id], count, total) for label, count, total in rows
    ]
    return sorted(overviews, key=lambda overview: overview.path.lower())


def label_paths(labels: list[Label]) -> dict[int, str]:
    """Full path per label id, for example "Wonen / Huur"."""
    by_id = {label.id: label for label in labels}
    return {label.id: PATH_SEPARATOR.join(ancestor_names(label, by_id)) for label in labels}


def ancestor_names(label: Label, by_id: dict[int, Label]) -> list[str]:
    """Names from the top level down to this label."""
    names = [label.name]
    parent_id = label.parent_id
    while parent_id is not None and parent_id in by_id and len(names) <= len(by_id):
        names.insert(0, by_id[parent_id].name)
        parent_id = by_id[parent_id].parent_id
    return names


def require_label(session: Session, label_id: int) -> Label:
    """The label with this id; raises LabelError if it does not exist."""
    label = session.get(Label, label_id)
    if label is None:
        raise LabelError("Dit label bestaat niet (meer).")
    return label


def find_label_by_name(session: Session, name: str) -> Label | None:
    """Label with this name, ignoring case and extra spaces."""
    return session.scalar(select(Label).where(Label.name == clean_name(name)))


def create_label(session: Session, data: LabelInput) -> Label:
    """Validate and store a new label."""
    label = Label(**validated_fields(session, data, label_id=None))
    session.add(label)
    session.commit()
    return label


def get_or_create_label(session: Session, name: str) -> Label:
    """Existing label with this name, or a new one."""
    return find_label_by_name(session, name) or create_label(session, LabelInput(name=name))


def update_label(session: Session, label_id: int, data: LabelInput) -> Label:
    """Validate and save changes to a label (rename, color, parent, description)."""
    label = require_label(session, label_id)
    for field, value in validated_fields(session, data, label_id).items():
        setattr(label, field, value)
    session.commit()
    return label


def delete_label(session: Session, label_id: int) -> None:
    """Delete a label; its links go too and its sublabels move to the top level."""
    require_label(session, label_id)
    session.execute(delete(Label).where(Label.id == label_id))
    session.commit()


def merge_labels(session: Session, source_id: int, target_id: int) -> int:
    """Move everything from the source label to the target, then delete the source.

    Returns the number of transactions that got the target label.
    """
    ensure_mergeable(session, source_id, target_id)
    moved = copy_links(session, source_id, target_id)
    session.execute(update(Label).where(Label.parent_id == source_id).values(parent_id=target_id))
    session.execute(
        update(LabelRule).where(LabelRule.label_id == source_id).values(label_id=target_id)
    )
    session.execute(delete(Label).where(Label.id == source_id))
    session.commit()
    return moved


def ensure_mergeable(session: Session, source_id: int, target_id: int) -> None:
    """Both labels exist, differ, and the target is not inside the source."""
    if source_id == target_id:
        raise LabelError("Kies een ander label om mee samen te voegen.")
    require_label(session, source_id)
    target = require_label(session, target_id)
    if source_id in ancestor_ids(session, target):
        raise LabelError("Je kunt een label niet samenvoegen met een eigen sublabel.")


def copy_links(session: Session, source_id: int, target_id: int) -> int:
    """Give every transaction of the source label also the target label."""
    rows = select(
        TransactionLabel.transaction_id,
        literal(target_id),
        TransactionLabel.source,
        TransactionLabel.created_at,
    ).where(TransactionLabel.label_id == source_id)
    statement = (
        sqlite_insert(TransactionLabel).from_select(LINK_COLUMNS, rows).on_conflict_do_nothing()
    )
    return cast(CursorResult[Any], session.execute(statement)).rowcount


def add_label_to_transaction(session: Session, transaction_id: int, label_id: int) -> None:
    """Attach a label to one transaction (nothing happens if it is already there)."""
    require_label(session, label_id)
    statement = (
        sqlite_insert(TransactionLabel)
        .values(
            transaction_id=transaction_id,
            label_id=label_id,
            source=SOURCE_MANUAL,
            created_at=utc_now(),
        )
        .on_conflict_do_nothing()
    )
    session.execute(statement)
    session.commit()


def remove_label_from_transaction(session: Session, transaction_id: int, label_id: int) -> None:
    """Detach a label from one transaction."""
    session.execute(
        delete(TransactionLabel).where(
            TransactionLabel.transaction_id == transaction_id,
            TransactionLabel.label_id == label_id,
        )
    )
    session.commit()


def bulk_add_label(session: Session, search: TransactionFilter, label_id: int) -> int:
    """Give every matching transaction the label in one statement. Returns how many got it."""
    require_label(session, label_id)
    added = add_label_where(session, filter_conditions(search), label_id, SOURCE_BULK)
    session.commit()
    return added


def add_label_where(
    session: Session, conditions: list[ColumnElement[bool]], label_id: int, source: str
) -> int:
    """Link the label to every transaction meeting the conditions (without commit).

    Transactions that already have the label keep their link. Returns how many got it.
    """
    rows = select(
        Transaction.id,
        literal(label_id),
        literal(source),
        literal(utc_now(), DateTime()),
    ).where(true(), *conditions)  # SQLite needs a WHERE before ON CONFLICT
    statement = (
        sqlite_insert(TransactionLabel).from_select(LINK_COLUMNS, rows).on_conflict_do_nothing()
    )
    return cast(CursorResult[Any], session.execute(statement)).rowcount


def bulk_remove_label(session: Session, search: TransactionFilter, label_id: int) -> int:
    """Remove the label from every matching transaction. Returns how many lost it."""
    removed = remove_label_where(session, search, label_id)
    session.commit()
    return removed


def bulk_add_labels(session: Session, search: TransactionFilter, label_ids: list[int]) -> int:
    """Give every matching transaction all labels. Returns the most that got one label.

    The matching transactions are fixed first: adding the first label must not change
    which transactions get the next one (for example with the "without label" filter).
    """
    for label_id in label_ids:
        require_label(session, label_id)
    targets = fixed_targets(session, search, len(label_ids))
    added = [
        sum(
            add_label_where(session, filter_conditions(target), label_id, SOURCE_BULK)
            for target in targets
        )
        for label_id in label_ids
    ]
    session.commit()
    return max(added, default=0)


def bulk_remove_labels(session: Session, search: TransactionFilter, label_ids: list[int]) -> int:
    """Remove all labels from every matching transaction. Returns the most that lost one."""
    targets = fixed_targets(session, search, len(label_ids))
    removed = [
        sum(remove_label_where(session, target, label_id) for target in targets)
        for label_id in label_ids
    ]
    session.commit()
    return max(removed, default=0)


def fixed_targets(
    session: Session, search: TransactionFilter, label_count: int
) -> list[TransactionFilter]:
    """The search itself for one label; otherwise its current matches, as id batches."""
    if label_count <= 1:
        return [search]
    ids = list(session.scalars(matching_ids(search)))
    return [
        TransactionFilter(transaction_ids=tuple(ids[start : start + ID_BATCH_SIZE]))
        for start in range(0, len(ids), ID_BATCH_SIZE)
    ]


def remove_label_where(session: Session, search: TransactionFilter, label_id: int) -> int:
    """Remove the label from every matching transaction (without commit)."""
    statement = delete(TransactionLabel).where(
        TransactionLabel.label_id == label_id,
        TransactionLabel.transaction_id.in_(matching_ids(search)),
    )
    return cast(CursorResult[Any], session.execute(statement)).rowcount


def count_having_label(session: Session, search: TransactionFilter, label_id: int) -> int:
    """How many matching transactions already have the label."""
    with_label = replace(search, labels_all=(*search.labels_all, label_id))
    return calculate_totals(session, with_label).count


def validated_fields(session: Session, data: LabelInput, label_id: int | None) -> dict[str, Any]:
    """Checked and cleaned label fields; raises LabelError with a Dutch message."""
    name = clean_name(data.name)
    ensure_name_is_valid(session, name, label_id)
    if not COLOR_PATTERN.fullmatch(data.color):
        raise LabelError("Kies een geldige kleur.")
    ensure_valid_parent(session, data.parent_id, label_id)
    return {
        "name": name,
        "color": data.color.lower(),
        "parent_id": data.parent_id,
        "description": clean_name(data.description or "") or None,
    }


def clean_name(name: str) -> str:
    """Trim and collapse whitespace."""
    return " ".join(name.split())


def ensure_name_is_valid(session: Session, name: str, label_id: int | None) -> None:
    """The name is present, not too long, and not used by another label."""
    if not name:
        raise LabelError("Geef het label een naam.")
    if len(name) > MAX_NAME_LENGTH:
        raise LabelError(f"Een labelnaam mag maximaal {MAX_NAME_LENGTH} tekens hebben.")
    existing = find_label_by_name(session, name)
    if existing is not None and existing.id != label_id:
        raise LabelError(f"Er bestaat al een label '{existing.name}'.")


def ensure_valid_parent(session: Session, parent_id: int | None, label_id: int | None) -> None:
    """The parent exists and is neither the label itself nor one of its sublabels."""
    if parent_id is None:
        return
    parent = require_label(session, parent_id)
    if label_id is not None and label_id in {parent.id, *ancestor_ids(session, parent)}:
        raise LabelError("Een label kan niet onder zichzelf of een eigen sublabel hangen.")


def ancestor_ids(session: Session, label: Label) -> set[int]:
    """Ids of all labels above this one."""
    found: set[int] = set()
    parent_id = label.parent_id
    while parent_id is not None and parent_id not in found:
        found.add(parent_id)
        parent = session.get(Label, parent_id)
        parent_id = parent.parent_id if parent else None
    return found
