"""Tests for label management and (bulk) labelling."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Label, TransactionLabel
from app.db.queries import TransactionFilter
from app.services.label_service import (
    LabelError,
    LabelInput,
    add_label_to_transaction,
    bulk_add_label,
    bulk_add_labels,
    bulk_remove_label,
    bulk_remove_labels,
    count_having_label,
    create_label,
    delete_label,
    get_or_create_label,
    label_overviews,
    merge_labels,
    remove_label_from_transaction,
    update_label,
)
from tests.factories import attach, make_label, make_transaction


def label_names_of(session: Session, transaction_id: int) -> set[str]:
    """Names of the labels a transaction has."""
    query = (
        select(Label.name)
        .join(TransactionLabel)
        .where(TransactionLabel.transaction_id == transaction_id)
    )
    return set(session.scalars(query))


def test_acceptance_bulk_label_all_search_results(session: Session) -> None:
    """SPEC phase 3: label all 137 hits in one action; other labels stay."""
    hits = [make_transaction(session, description=f"ALBERT HEIJN {n}") for n in range(137)]
    make_transaction(session, description="Jumbo")
    attach(session, hits[0], make_label(session, "Weekend"))
    groceries = create_label(session, LabelInput(name="Boodschappen"))
    added = bulk_add_label(session, TransactionFilter(text="albert heijn"), groceries.id)
    assert added == 137
    assert label_names_of(session, hits[0].id) == {"Weekend", "Boodschappen"}
    sources = set(
        session.scalars(
            select(TransactionLabel.source).where(TransactionLabel.label_id == groceries.id)
        )
    )
    assert sources == {"bulk"}


def test_bulk_add_skips_transactions_that_already_have_the_label(session: Session) -> None:
    label = make_label(session, "Eten")
    first = make_transaction(session)
    make_transaction(session)
    attach(session, first, label)
    assert count_having_label(session, TransactionFilter(), label.id) == 1
    assert bulk_add_label(session, TransactionFilter(), label.id) == 1


def test_bulk_remove_only_touches_matching_transactions(session: Session) -> None:
    label = make_label(session, "Eten")
    keep = make_transaction(session, description="houden")
    drop = make_transaction(session, description="weg")
    attach(session, keep, label)
    attach(session, drop, label)
    assert bulk_remove_label(session, TransactionFilter(text="weg"), label.id) == 1
    assert label_names_of(session, keep.id) == {"Eten"}
    assert label_names_of(session, drop.id) == set()


def test_add_and_remove_label_on_one_transaction(session: Session) -> None:
    transaction = make_transaction(session)
    label = make_label(session, "Eten")
    add_label_to_transaction(session, transaction.id, label.id)
    add_label_to_transaction(session, transaction.id, label.id)
    assert label_names_of(session, transaction.id) == {"Eten"}
    remove_label_from_transaction(session, transaction.id, label.id)
    assert label_names_of(session, transaction.id) == set()


def test_create_validates_name_and_color(session: Session) -> None:
    create_label(session, LabelInput(name="Eten"))
    with pytest.raises(LabelError, match="bestaat al"):
        create_label(session, LabelInput(name="  eten "))
    with pytest.raises(LabelError, match="naam"):
        create_label(session, LabelInput(name="   "))
    with pytest.raises(LabelError, match="kleur"):
        create_label(session, LabelInput(name="Wonen", color="rood"))


def test_get_or_create_reuses_existing_label_ignoring_case(session: Session) -> None:
    existing = create_label(session, LabelInput(name="Boodschappen"))
    assert get_or_create_label(session, "boodschappen").id == existing.id
    assert get_or_create_label(session, "Nieuw  label").name == "Nieuw label"


def test_rename_and_change_color(session: Session) -> None:
    label = create_label(session, LabelInput(name="Eten"))
    update_label(session, label.id, LabelInput(name="Boodschappen", color="#FF0000"))
    assert (label.name, label.color) == ("Boodschappen", "#ff0000")


def test_parent_cannot_create_a_cycle(session: Session) -> None:
    home = create_label(session, LabelInput(name="Wonen"))
    rent = create_label(session, LabelInput(name="Huur", parent_id=home.id))
    with pytest.raises(LabelError, match="sublabel"):
        update_label(session, home.id, LabelInput(name="Wonen", parent_id=rent.id))
    with pytest.raises(LabelError, match="sublabel"):
        update_label(session, home.id, LabelInput(name="Wonen", parent_id=home.id))


def test_overview_has_paths_counts_and_net_totals(session: Session) -> None:
    home = make_label(session, "Wonen")
    rent = make_label(session, "Huur", parent=home)
    attach(session, make_transaction(session, amount_cents=-95000), rent)
    attach(session, make_transaction(session, amount_cents=5000), rent)
    session.commit()
    overview = {item.path: item for item in label_overviews(session)}
    assert list(overview) == ["Wonen", "Wonen / Huur"]
    assert (overview["Wonen / Huur"].transaction_count, overview["Wonen / Huur"].total_cents) == (
        2,
        -90000,
    )
    assert overview["Wonen"].transaction_count == 0


def test_merge_moves_links_children_and_deletes_source(session: Session) -> None:
    source, target = make_label(session, "AH"), make_label(session, "Boodschappen")
    child = make_label(session, "AH To Go", parent=source)
    both = make_transaction(session)
    only_source = make_transaction(session)
    attach(session, both, source)
    attach(session, both, target)
    attach(session, only_source, source)
    assert merge_labels(session, source.id, target.id) == 1
    assert label_names_of(session, both.id) == {"Boodschappen"}
    assert label_names_of(session, only_source.id) == {"Boodschappen"}
    session.refresh(child)
    assert child.parent_id == target.id
    assert session.get(Label, source.id) is None


def test_merge_into_own_sublabel_is_refused(session: Session) -> None:
    parent = make_label(session, "Wonen")
    child = make_label(session, "Huur", parent=parent)
    with pytest.raises(LabelError):
        merge_labels(session, parent.id, child.id)
    with pytest.raises(LabelError):
        merge_labels(session, parent.id, parent.id)


def test_delete_label_keeps_transactions_and_lifts_sublabels(session: Session) -> None:
    parent = make_label(session, "Wonen")
    child = make_label(session, "Huur", parent=parent)
    transaction = make_transaction(session)
    attach(session, transaction, parent)
    delete_label(session, parent.id)
    session.refresh(child)
    assert child.parent_id is None
    assert label_names_of(session, transaction.id) == set()


def test_bulk_add_labels_fixes_the_targets_first(session: Session) -> None:
    first = make_transaction(session, description="Bakker")
    second = make_transaction(session, description="Bakker")
    bread = make_label(session, "Brood")
    baker = make_label(session, "Bakker")
    search = TransactionFilter(unlabeled=True)
    assert bulk_add_labels(session, search, [bread.id, baker.id]) == 2
    for transaction in (first, second):
        session.refresh(transaction)
        assert sorted(link.label_id for link in transaction.label_links) == sorted(
            [bread.id, baker.id]
        )
    assert bulk_remove_labels(session, TransactionFilter(), [bread.id, baker.id]) == 2
