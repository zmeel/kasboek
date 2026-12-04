"""Tests for TransactionFilter: every option on its own and combined."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import KIND_TAG, Transaction
from app.db.queries import Direction, TransactionFilter, filter_conditions
from tests.factories import attach, make_account, make_label, make_transaction


def matching_descriptions(session: Session, search: TransactionFilter) -> set[str | None]:
    """Descriptions of the transactions that match the filter."""
    query = select(Transaction.description).where(*filter_conditions(search))
    return set(session.scalars(query))


def test_empty_filter_matches_everything(session: Session) -> None:
    make_transaction(session, description="A")
    make_transaction(session, description="B")
    assert matching_descriptions(session, TransactionFilter()) == {"A", "B"}


def test_text_is_case_insensitive_and_searches_several_fields(session: Session) -> None:
    make_transaction(session, description="ALBERT HEIJN 1234")
    make_transaction(session, description="Pin", notes="Betaling Albert Heijn")
    make_transaction(session, description="Jumbo")
    found = matching_descriptions(session, TransactionFilter(text="albert heijn"))
    assert found == {"ALBERT HEIJN 1234", "Pin"}


def test_every_word_must_match(session: Session) -> None:
    make_transaction(session, description="Albert Heijn Utrecht")
    make_transaction(session, description="Albert Heijn Amsterdam")
    assert matching_descriptions(session, TransactionFilter(text="heijn utrecht")) == {
        "Albert Heijn Utrecht"
    }


def test_text_matches_counterparty_account(session: Session) -> None:
    make_transaction(session, description="Huur", counterparty_account="NL00TEST0000000096")
    make_transaction(session, description="Anders")
    assert matching_descriptions(session, TransactionFilter(text="test0000000096")) == {"Huur"}


def test_text_that_looks_like_an_amount_matches_the_amount(session: Session) -> None:
    make_transaction(session, description="Twijn", amount_cents=-5148)
    make_transaction(session, description="Anders", amount_cents=-5149)
    assert matching_descriptions(session, TransactionFilter(text="51,48")) == {"Twijn"}


def test_percent_and_underscore_are_literal(session: Session) -> None:
    make_transaction(session, description="100% korting")
    make_transaction(session, description="1000 korting")
    assert matching_descriptions(session, TransactionFilter(text="100%")) == {"100% korting"}


def test_period_is_inclusive(session: Session) -> None:
    for day in (1, 15, 31):
        make_transaction(session, description=str(day), booking_date=date(2026, 1, day))
    search = TransactionFilter(date_from=date(2026, 1, 15), date_to=date(2026, 1, 31))
    assert matching_descriptions(session, search) == {"15", "31"}


def test_amount_range_uses_absolute_values(session: Session) -> None:
    make_transaction(session, description="uit", amount_cents=-2500)
    make_transaction(session, description="in", amount_cents=2500)
    make_transaction(session, description="klein", amount_cents=-500)
    search = TransactionFilter(amount_min_cents=1000, amount_max_cents=2500)
    assert matching_descriptions(session, search) == {"uit", "in"}


def test_direction(session: Session) -> None:
    make_transaction(session, description="uit", amount_cents=-100)
    make_transaction(session, description="in", amount_cents=100)
    assert matching_descriptions(session, TransactionFilter(direction=Direction.IN)) == {"in"}
    assert matching_descriptions(session, TransactionFilter(direction=Direction.OUT)) == {"uit"}


def test_accounts(session: Session) -> None:
    savings = make_account(session, "T1234567")
    make_transaction(session, description="betaal")
    make_transaction(session, description="spaar", account=savings)
    search = TransactionFilter(account_ids=(savings.id,))
    assert matching_descriptions(session, search) == {"spaar"}


def test_labels_any_none_and_unlabeled_include_sublabels(session: Session) -> None:
    home = make_label(session, "Wonen")
    rent = make_label(session, "Huur", parent=home)
    food = make_label(session, "Eten")
    attach(session, make_transaction(session, description="huur"), rent)
    attach(session, make_transaction(session, description="wonen"), home)
    attach(session, make_transaction(session, description="eten"), food)
    make_transaction(session, description="geen")
    assert matching_descriptions(session, TransactionFilter(labels_any=(home.id,))) == {
        "huur",
        "wonen",
    }
    assert matching_descriptions(session, TransactionFilter(labels_any=(rent.id,))) == {"huur"}
    assert matching_descriptions(session, TransactionFilter(labels_none=(home.id,))) == {
        "eten",
        "geen",
    }
    assert matching_descriptions(session, TransactionFilter(unlabeled=True)) == {"geen"}


def test_tags_any_all_and_none(session: Session) -> None:
    holiday = make_label(session, "Vakantie", kind=KIND_TAG)
    work = make_label(session, "Zakelijk", kind=KIND_TAG)
    both = make_transaction(session, description="beide")
    only_holiday = make_transaction(session, description="vakantie")
    make_transaction(session, description="geen")
    attach(session, both, holiday)
    attach(session, both, work)
    attach(session, only_holiday, holiday)
    tags = (holiday.id, work.id)
    assert matching_descriptions(session, TransactionFilter(tags_any=tags)) == {"beide", "vakantie"}
    assert matching_descriptions(session, TransactionFilter(tags_all=tags)) == {"beide"}
    assert matching_descriptions(session, TransactionFilter(tags_none=(work.id,))) == {
        "vakantie",
        "geen",
    }


def test_transaction_types(session: Session) -> None:
    make_transaction(session, description="pin", transaction_type="Betaalautomaat")
    make_transaction(session, description="incasso", transaction_type="Incasso")
    search = TransactionFilter(transaction_types=("Incasso",))
    assert matching_descriptions(session, search) == {"incasso"}


def test_internal_transfers_can_be_left_out(session: Session) -> None:
    make_transaction(session, description="sparen", is_internal_transfer=True)
    make_transaction(session, description="pin")
    search = TransactionFilter(include_transfers=False)
    assert matching_descriptions(session, search) == {"pin"}


def test_selected_ids(session: Session) -> None:
    chosen = make_transaction(session, description="gekozen")
    make_transaction(session, description="anders")
    search = TransactionFilter(transaction_ids=(chosen.id,))
    assert matching_descriptions(session, search) == {"gekozen"}


def test_options_combine_with_and(session: Session) -> None:
    make_transaction(session, description="AH", amount_cents=-5000)
    make_transaction(session, description="AH", amount_cents=-500, booking_date=date(2025, 1, 1))
    search = TransactionFilter(text="ah", amount_min_cents=1000, date_from=date(2026, 1, 1))
    query = select(Transaction.amount_cents).where(*filter_conditions(search))
    assert list(session.scalars(query)) == [-5000]


def test_counterparty_must_match_exactly(session: Session) -> None:
    make_transaction(session, description="A", counterparty_name="Albert Heijn")
    make_transaction(session, description="B", counterparty_name="Albert Heijn Utrecht")
    found = matching_descriptions(session, TransactionFilter(counterparty="Albert Heijn"))
    assert found == {"A"}


def test_weekdays_use_iso_numbers(session: Session) -> None:
    make_transaction(session, description="maandag", booking_date=date(2026, 1, 5))
    make_transaction(session, description="zaterdag", booking_date=date(2026, 1, 10))
    make_transaction(session, description="zondag", booking_date=date(2026, 1, 11))
    weekend = TransactionFilter(weekdays=(6, 7))
    assert matching_descriptions(session, weekend) == {"zaterdag", "zondag"}
    assert matching_descriptions(session, TransactionFilter(weekdays=(1,))) == {"maandag"}
