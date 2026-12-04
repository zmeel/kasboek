"""Label rules: storing searches, applying them on import and by hand, and the web pages."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from app.db.filter_json import filter_from_json, filter_to_json
from app.db.models import KIND_TAG, Label, LabelRule, Transaction, TransactionTag
from app.db.queries import Direction, TransactionFilter
from app.services.import_service import run_import
from app.services.label_service import delete_label, merge_labels
from app.services.rule_service import (
    SOURCE_RULE,
    RuleError,
    apply_active_rules,
    apply_rule,
    create_rule,
    delete_rule,
    rule_label_count,
    rule_overviews,
    set_rule_active,
)
from app.web.filter_description import Names, describe_filter
from app.web.filter_params import filter_from_params, params_from_filter
from tests.factories import attach, make_label, make_transaction
from tests.helpers import fixture_bytes

FULL_FILTER = TransactionFilter(
    text="koffie bar",
    date_from=date(2026, 1, 1),
    date_to=date(2026, 3, 31),
    amount_min_cents=250,
    amount_max_cents=123456,
    direction=Direction.OUT,
    account_ids=(1, 2),
    labels_any=(3,),
    labels_none=(4,),
    unlabeled=True,
    tags_any=(5,),
    tags_none=(6,),
    transaction_types=("Betaalautomaat",),
    include_transfers=False,
    counterparty="Koffiebar",
    counterparty_account="NL00TEST0000000005",
    weekdays=(1, 6),
)
COFFEE = TransactionFilter(text="koffiebar")


def labels_of(session: Session, label: Label) -> list[tuple[int, str | None]]:
    """(transaction id, source) of every transaction with the label, or with the tag."""
    session.expire_all()
    if label.is_tag:
        tag_query = select(TransactionTag.transaction_id, TransactionTag.source)
        rows = list(session.execute(tag_query.where(TransactionTag.label_id == label.id)))
    else:
        label_query = select(Transaction.id, Transaction.label_source)
        rows = list(session.execute(label_query.where(Transaction.label_id == label.id)))
    return sorted((transaction_id, source) for transaction_id, source in rows)


def test_filter_survives_json() -> None:
    assert filter_from_json(filter_to_json(FULL_FILTER)) == FULL_FILTER


def test_filter_json_is_canonical_and_minimal() -> None:
    first = TransactionFilter(account_ids=(1, 2), text="x")
    second = TransactionFilter(text="x", account_ids=(2, 1))
    assert filter_to_json(first) == filter_to_json(second) == '{"account_ids": [1, 2], "text": "x"}'
    assert filter_to_json(TransactionFilter()) == "{}"


def test_unknown_json_keys_are_ignored() -> None:
    assert filter_from_json('{"text": "a", "old_option": 1}') == TransactionFilter(text="a")


def test_old_rules_with_all_labels_read_as_one_label() -> None:
    assert filter_from_json('{"labels_all": [3]}') == TransactionFilter(labels_any=(3,))


def test_filter_survives_url_parameters() -> None:
    for search in (FULL_FILTER, TransactionFilter(tags_all=(1, 2), direction=Direction.IN)):
        params = QueryParams(params_from_filter(search))
        assert filter_from_params(params).search == search


def test_filter_description() -> None:
    names = Names(
        labels={3: "Horeca", 4: "Werk", 5: "Vakantie", 6: "Zakelijk"},
        accounts={1: "Betaal", 2: "Sparen"},
    )
    phrases = describe_filter(FULL_FILTER, names)
    assert phrases[0] == "zoekt “koffie bar”"
    assert "vanaf 01-01-2026" in phrases
    assert "bedrag vanaf € 2,50" in phrases
    assert "met label Horeca" in phrases
    assert "zonder label Werk" in phrases
    assert "met tag Vakantie" in phrases
    assert "zonder tag Zakelijk" in phrases
    assert "alleen uitgaven" in phrases
    assert "rekening Betaal of Sparen" in phrases
    assert "op ma, za" in phrases
    assert phrases[-1] == "zonder interne overboekingen"


def test_new_import_gets_labels_from_active_rules(session: Session) -> None:
    coffee = make_label(session, "Koffie")
    energy = make_label(session, "Energie")
    create_rule(session, coffee.id, COFFEE)
    rule = create_rule(session, energy.id, TransactionFilter(text="energie"))
    set_rule_active(session, rule.id, False)
    batch = run_import(session, "ing.csv", fixture_bytes("ing_checking_jan_feb.csv"))
    assert [source for _, source in labels_of(session, coffee)] == [SOURCE_RULE, SOURCE_RULE]
    assert labels_of(session, energy) == []
    assert rule_label_count(session, batch.id) == 2


def test_import_rules_only_touch_the_new_transactions(session: Session) -> None:
    coffee = make_label(session, "Koffie")
    old = make_transaction(session, description="Koffiebar oud")
    create_rule(session, coffee.id, COFFEE)
    run_import(session, "ing.csv", fixture_bytes("ing_checking_jan_feb.csv"))
    assert old.id not in [transaction_id for transaction_id, _ in labels_of(session, coffee)]


def test_apply_rule_by_hand_labels_everything_and_keeps_existing_links(
    session: Session,
) -> None:
    coffee = make_label(session, "Koffie")
    by_hand = make_transaction(session, description="Koffiebar")
    other = make_transaction(session, description="Koffiebar centrum")
    make_transaction(session, description="Supermarkt")
    attach(session, by_hand, coffee)
    rule = create_rule(session, coffee.id, COFFEE)
    assert apply_rule(session, rule.id) == 1
    assert labels_of(session, coffee) == [(by_hand.id, "manual"), (other.id, SOURCE_RULE)]


def test_a_label_rule_never_replaces_a_label(session: Session) -> None:
    coffee, lunch = make_label(session, "Koffie"), make_label(session, "Lunch")
    chosen = make_transaction(session, description="Koffiebar")
    attach(session, chosen, lunch)
    rule = create_rule(session, coffee.id, COFFEE)
    assert apply_rule(session, rule.id) == 0
    assert labels_of(session, lunch) == [(chosen.id, "manual")]


def test_the_oldest_label_rule_wins(session: Session) -> None:
    coffee, drinks = make_label(session, "Koffie"), make_label(session, "Dranken")
    transaction = make_transaction(session, description="Koffiebar")
    create_rule(session, coffee.id, COFFEE)
    create_rule(session, drinks.id, TransactionFilter(text="bar"))
    assert apply_active_rules(session) == 1
    assert labels_of(session, coffee) == [(transaction.id, SOURCE_RULE)]


def test_a_tag_rule_adds_the_tag_next_to_the_label(session: Session) -> None:
    coffee = make_label(session, "Koffie")
    treat = make_label(session, "Traktatie", kind=KIND_TAG)
    transaction = make_transaction(session, description="Koffiebar")
    attach(session, transaction, coffee)
    create_rule(session, treat.id, COFFEE)
    assert apply_active_rules(session) == 1
    assert labels_of(session, treat) == [(transaction.id, SOURCE_RULE)]
    assert labels_of(session, coffee) == [(transaction.id, "manual")]


def test_apply_all_active_rules(session: Session) -> None:
    coffee = make_label(session, "Koffie")
    make_transaction(session, description="Koffiebar")
    create_rule(session, coffee.id, COFFEE)
    assert apply_active_rules(session) == 1
    assert apply_active_rules(session) == 0


@pytest.mark.parametrize(
    ("search", "message"),
    [
        (TransactionFilter(), "zonder zoekcriteria"),
        (TransactionFilter(include_transfers=False), "zonder zoekcriteria"),
        (TransactionFilter(transaction_ids=(1,)), "aangevinkte"),
    ],
)
def test_unusable_rules_are_refused(
    session: Session, search: TransactionFilter, message: str
) -> None:
    label = make_label(session, "Koffie")
    with pytest.raises(RuleError, match=message):
        create_rule(session, label.id, search)


def test_duplicate_rule_is_refused(session: Session) -> None:
    label = make_label(session, "Koffie")
    create_rule(session, label.id, COFFEE)
    with pytest.raises(RuleError, match="bestaat al"):
        create_rule(session, label.id, COFFEE)


def test_deleting_a_rule_keeps_its_labels(session: Session) -> None:
    coffee = make_label(session, "Koffie")
    make_transaction(session, description="Koffiebar")
    rule = create_rule(session, coffee.id, COFFEE)
    apply_rule(session, rule.id)
    delete_rule(session, rule.id)
    assert len(labels_of(session, coffee)) == 1
    assert rule_overviews(session) == []


def test_rules_follow_their_label(session: Session) -> None:
    coffee = make_label(session, "Koffie")
    drinks = make_label(session, "Dranken")
    create_rule(session, coffee.id, COFFEE)
    merge_labels(session, coffee.id, drinks.id)
    assert [item.rule.label.name for item in rule_overviews(session)] == ["Dranken"]
    delete_label(session, drinks.id)
    assert session.scalars(select(LabelRule)).all() == []


def test_overview_counts_current_matches(session: Session) -> None:
    coffee = make_label(session, "Koffie")
    make_transaction(session, description="Koffiebar")
    make_transaction(session, description="Koffiebar")
    create_rule(session, coffee.id, COFFEE)
    assert [item.match_count for item in rule_overviews(session)] == [2]


def test_bulk_label_can_save_the_search_as_rule(client: TestClient, session: Session) -> None:
    make_transaction(session, description="Koffiebar")
    session.commit()
    form = {"actie": "label_geven", "label_name": "Koffie", "filter_query": "q=koffiebar"}
    confirm = client.post("/transacties/bulk", data=form)
    assert "Ook als regel opslaan" in confirm.text
    done = client.post("/transacties/bulk/uitvoeren", data={**form, "regel": "1"})
    assert "opgeslagen als regel" in done.text
    overview = rule_overviews(session)
    assert [item.search for item in overview] == [COFFEE]
    again = client.post("/transacties/bulk/uitvoeren", data={**form, "regel": "1"})
    assert "De regel is niet opgeslagen: Deze regel bestaat al." in again.text


def test_rules_page_lists_and_manages_rules(client: TestClient, session: Session) -> None:
    coffee = make_label(session, "Koffie")
    make_transaction(session, description="Koffiebar")
    rule = create_rule(session, coffee.id, COFFEE)
    page = client.get("/regels")
    assert "zoekt “koffiebar”" in page.text
    assert 'href="/transacties?q=koffiebar"' in page.text
    applied = client.post(f"/regels/{rule.id}/toepassen")
    assert "De regel heeft 1 labels of tags gegeven." in applied.text
    switched = client.post(f"/regels/{rule.id}/actief", data={"is_active": "false"})
    assert "De regel staat uit." in switched.text
    deleted = client.post(f"/regels/{rule.id}/verwijderen")
    assert "De regel is verwijderd" in deleted.text
    assert "Nog geen regels." in deleted.text


def test_apply_all_rules_via_page(client: TestClient, session: Session) -> None:
    coffee = make_label(session, "Koffie")
    make_transaction(session, description="Koffiebar")
    create_rule(session, coffee.id, COFFEE)
    response = client.post("/regels/toepassen")
    assert "De regels hebben 1 labels en tags gegeven." in response.text


def test_import_page_reports_rule_labels(client: TestClient, session: Session) -> None:
    coffee = make_label(session, "Koffie")
    create_rule(session, coffee.id, COFFEE)
    batch = run_import(session, "ing.csv", fixture_bytes("ing_checking_jan_feb.csv"))
    response = client.get(f"/importeren?geimporteerd={batch.id}")
    assert "Labelregels hebben 2 labels en tags toegekend." in response.text
