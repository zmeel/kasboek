"""Tests for labels and tags: management and (bulk) labelling."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import KIND_TAG, Label, LabelRule, Transaction, TransactionTag
from app.db.queries import TransactionFilter
from app.services.label_service import (
    LabelError,
    LabelInput,
    add_tag_to_transaction,
    bulk_add_tags,
    bulk_clear_label,
    bulk_remove_tags,
    bulk_set_label,
    count_having_tag,
    create_label,
    delete_all_labels,
    delete_label,
    get_or_create_label,
    label_counts,
    label_overviews,
    merge_labels,
    remove_tag_from_transaction,
    set_transaction_label,
    tag_overviews,
    update_label,
)
from tests.factories import attach, make_label, make_transaction


def label_of(session: Session, transaction: Transaction) -> str | None:
    """Name of the label of a transaction, fresh from the database."""
    session.refresh(transaction)
    return transaction.label.name if transaction.label else None


def tag_names_of(session: Session, transaction_id: int) -> set[str]:
    """Names of the tags a transaction has."""
    query = (
        select(Label.name)
        .join(TransactionTag, TransactionTag.label_id == Label.id)
        .where(TransactionTag.transaction_id == transaction_id)
    )
    return set(session.scalars(query))


def make_tag(session: Session, name: str) -> Label:
    """A new tag."""
    return make_label(session, name, kind=KIND_TAG)


def test_acceptance_bulk_label_all_search_results(session: Session) -> None:
    """SPEC phase 3: label all 137 hits in one action; a label replaces the old one."""
    hits = [make_transaction(session, description=f"ALBERT HEIJN {n}") for n in range(137)]
    other = make_transaction(session, description="Jumbo")
    attach(session, hits[0], make_label(session, "Weekend"))
    attach(session, other, make_label(session, "Supermarkt"))
    groceries = create_label(session, LabelInput(name="Boodschappen"))
    changed = bulk_set_label(session, TransactionFilter(text="albert heijn"), groceries.id)
    assert changed == 137
    assert (label_of(session, hits[0]), label_of(session, other)) == ("Boodschappen", "Supermarkt")
    sources = set(
        session.scalars(
            select(Transaction.label_source).where(Transaction.label_id == groceries.id)
        )
    )
    assert sources == {"bulk"}


def test_bulk_set_label_skips_transactions_that_already_have_it(session: Session) -> None:
    label = make_label(session, "Eten")
    first = make_transaction(session)
    make_transaction(session)
    attach(session, first, label)
    assert bulk_set_label(session, TransactionFilter(), label.id) == 1


def test_label_counts_tell_how_many_change(session: Session) -> None:
    food, home = make_label(session, "Eten"), make_label(session, "Wonen")
    attach(session, make_transaction(session), food)
    attach(session, make_transaction(session), home)
    make_transaction(session)
    counts = label_counts(session, TransactionFilter(), food.id)
    assert (counts.total, counts.with_this_label, counts.with_other_label) == (3, 1, 1)
    assert counts.to_change == 2
    assert label_counts(session, TransactionFilter(), None).with_other_label == 2


def test_bulk_clear_label_only_touches_matching_transactions(session: Session) -> None:
    label = make_label(session, "Eten")
    keep = make_transaction(session, description="houden")
    drop = make_transaction(session, description="weg")
    attach(session, keep, label)
    attach(session, drop, label)
    assert bulk_clear_label(session, TransactionFilter(text="weg")) == 1
    assert (label_of(session, keep), label_of(session, drop)) == ("Eten", None)
    assert drop.label_source is None


def test_a_bulk_label_cannot_be_a_tag(session: Session) -> None:
    tag = make_tag(session, "Vakantie")
    with pytest.raises(LabelError, match="is een tag"):
        bulk_set_label(session, TransactionFilter(), tag.id)
    with pytest.raises(LabelError, match="is een label"):
        bulk_add_tags(session, TransactionFilter(), [make_label(session, "Eten").id])


def test_set_and_clear_the_label_of_one_transaction(session: Session) -> None:
    transaction = make_transaction(session)
    food, home = make_label(session, "Eten"), make_label(session, "Wonen")
    set_transaction_label(session, transaction.id, food.id)
    set_transaction_label(session, transaction.id, home.id)
    assert label_of(session, transaction) == "Wonen"
    assert transaction.label_source == "manual"
    set_transaction_label(session, transaction.id, None)
    assert label_of(session, transaction) is None


def test_add_and_remove_tag_on_one_transaction(session: Session) -> None:
    transaction = make_transaction(session)
    holiday, work = make_tag(session, "Vakantie"), make_tag(session, "Zakelijk")
    add_tag_to_transaction(session, transaction.id, holiday.id)
    add_tag_to_transaction(session, transaction.id, holiday.id)
    add_tag_to_transaction(session, transaction.id, work.id)
    assert tag_names_of(session, transaction.id) == {"Vakantie", "Zakelijk"}
    remove_tag_from_transaction(session, transaction.id, holiday.id)
    assert tag_names_of(session, transaction.id) == {"Zakelijk"}


def test_create_validates_name_and_color(session: Session) -> None:
    create_label(session, LabelInput(name="Eten"))
    with pytest.raises(LabelError, match="bestaat al een label"):
        create_label(session, LabelInput(name="  eten ", kind=KIND_TAG))
    with pytest.raises(LabelError, match="naam"):
        create_label(session, LabelInput(name="   "))
    with pytest.raises(LabelError, match="kleur"):
        create_label(session, LabelInput(name="Wonen", color="rood"))
    with pytest.raises(LabelError, match="label of tag"):
        create_label(session, LabelInput(name="Wonen", kind="map"))


def test_get_or_create_reuses_existing_label_ignoring_case(session: Session) -> None:
    existing = create_label(session, LabelInput(name="Boodschappen"))
    assert get_or_create_label(session, "boodschappen").id == existing.id
    assert get_or_create_label(session, "Nieuw  label").name == "Nieuw label"
    assert get_or_create_label(session, "Vakantie", KIND_TAG).is_tag
    with pytest.raises(LabelError, match="'Boodschappen' is een label, geen tag"):
        get_or_create_label(session, "boodschappen", KIND_TAG)


def test_rename_and_change_color_keeps_the_kind(session: Session) -> None:
    tag = create_label(session, LabelInput(name="Vakantie", kind=KIND_TAG))
    update_label(session, tag.id, LabelInput(name="Vakanties", color="#FF0000"))
    assert (tag.name, tag.color, tag.kind) == ("Vakanties", "#ff0000", KIND_TAG)


def test_labels_have_two_levels(session: Session) -> None:
    home = create_label(session, LabelInput(name="Wonen"))
    rent = create_label(session, LabelInput(name="Huur", parent_id=home.id))
    with pytest.raises(LabelError, match="geen sublabel is"):
        create_label(session, LabelInput(name="Kale huur", parent_id=rent.id))
    with pytest.raises(LabelError, match="heeft zelf sublabels"):
        update_label(
            session, home.id, LabelInput(name="Wonen", parent_id=make_label(session, "X").id)
        )
    with pytest.raises(LabelError, match="onder zichzelf"):
        update_label(session, rent.id, LabelInput(name="Huur", parent_id=rent.id))


def test_tags_have_no_parent_and_are_no_parent(session: Session) -> None:
    home = create_label(session, LabelInput(name="Wonen"))
    tag = create_label(session, LabelInput(name="Vakantie", kind=KIND_TAG))
    with pytest.raises(LabelError, match="tag valt nooit"):
        create_label(session, LabelInput(name="Zakelijk", kind=KIND_TAG, parent_id=home.id))
    with pytest.raises(LabelError, match="geen sublabel is"):
        create_label(session, LabelInput(name="Huur", parent_id=tag.id))


def test_overview_is_a_tree_and_main_labels_include_their_sublabels(session: Session) -> None:
    home = make_label(session, "Wonen")
    rent = make_label(session, "Huur", parent=home)
    make_label(session, "Auto")
    attach(session, make_transaction(session, amount_cents=-95000), rent)
    attach(session, make_transaction(session, amount_cents=5000), rent)
    attach(session, make_transaction(session, amount_cents=-1000), home)
    session.commit()
    overview = {
        item.path: (item.transaction_count, item.total_cents) for item in label_overviews(session)
    }
    assert list(overview) == ["Auto", "Wonen", "Wonen / Huur"]
    assert overview == {"Auto": (0, 0), "Wonen": (3, -91000), "Wonen / Huur": (2, -90000)}


def test_tag_overview_counts_tag_links(session: Session) -> None:
    holiday = make_tag(session, "Vakantie")
    make_label(session, "Eten")
    attach(session, make_transaction(session, amount_cents=-500), holiday)
    session.commit()
    assert [
        (item.label.name, item.transaction_count, item.total_cents)
        for item in tag_overviews(session)
    ] == [("Vakantie", 1, -500)]


def test_merge_moves_transactions_sublabels_and_rules(session: Session) -> None:
    source, target = make_label(session, "AH"), make_label(session, "Boodschappen")
    child = make_label(session, "AH To Go", parent=source)
    transaction = make_transaction(session)
    attach(session, transaction, source)
    session.add(LabelRule(label_id=source.id, filter_json='{"text": "ah"}'))
    session.commit()
    assert merge_labels(session, source.id, target.id) == 1
    assert label_of(session, transaction) == "Boodschappen"
    session.refresh(child)
    assert child.parent_id == target.id
    assert session.scalar(select(LabelRule.label_id)) == target.id
    assert session.get(Label, source.id) is None


def test_merge_tags_keeps_one_link_per_transaction(session: Session) -> None:
    source, target = make_tag(session, "Italie"), make_tag(session, "Vakantie")
    both = make_transaction(session)
    attach(session, both, source)
    attach(session, both, target)
    attach(session, make_transaction(session), source)
    assert merge_labels(session, source.id, target.id) == 1
    assert tag_names_of(session, both.id) == {"Vakantie"}


def test_merge_is_refused_across_kinds_and_into_sublabels(session: Session) -> None:
    parent = make_label(session, "Wonen")
    child = make_label(session, "Huur", parent=parent)
    other_child = make_label(session, "Benzine", parent=make_label(session, "Auto"))
    with pytest.raises(LabelError, match="eigen sublabel"):
        merge_labels(session, parent.id, child.id)
    with pytest.raises(LabelError, match="hoofdlabel"):
        merge_labels(session, parent.id, other_child.id)
    with pytest.raises(LabelError, match="tag met een tag"):
        merge_labels(session, parent.id, make_tag(session, "Vakantie").id)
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
    assert label_of(session, transaction) is None
    assert transaction.label_source is None


def test_bulk_add_tags_fixes_the_targets_first(session: Session) -> None:
    first = make_transaction(session, description="Bakker")
    second = make_transaction(session, description="Bakker")
    bread, baker = make_tag(session, "Brood"), make_tag(session, "Bakker")
    search = TransactionFilter(tags_none=(bread.id,))
    assert bulk_add_tags(session, search, [bread.id, baker.id]) == 2
    for transaction in (first, second):
        assert tag_names_of(session, transaction.id) == {"Brood", "Bakker"}
    assert count_having_tag(session, TransactionFilter(), bread.id) == 2
    assert bulk_remove_tags(session, TransactionFilter(), [bread.id, baker.id]) == 2


def test_delete_all_labels_keeps_the_transactions(session: Session) -> None:
    home = make_label(session, "Wonen")
    rent = make_label(session, "Huur", parent=home)
    holiday = make_tag(session, "Vakantie")
    transaction = make_transaction(session)
    attach(session, transaction, rent)
    attach(session, transaction, holiday)
    session.add(LabelRule(label_id=home.id, filter_json='{"text": "huur"}'))
    session.commit()
    deleted = delete_all_labels(session)
    assert (deleted.labels, deleted.tags, deleted.rules) == (2, 1, 1)
    assert session.scalars(select(Label)).all() == []
    assert session.scalars(select(LabelRule)).all() == []
    assert (label_of(session, transaction), tag_names_of(session, transaction.id)) == (None, set())
