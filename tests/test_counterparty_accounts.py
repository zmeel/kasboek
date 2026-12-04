"""Filtering on a counterparty account number, and the overview of all of them."""

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from app.db.models import Transaction
from app.db.queries import TransactionFilter
from app.services.counterparty_account_service import (
    AccountQuery,
    AccountSort,
    counterparty_accounts,
)
from app.services.search_service import search_transactions
from app.web.filter_description import Names, describe_filter
from app.web.filter_params import filter_from_params
from tests.factories import attach, make_account, make_label, make_transaction

BAKERY = "NL00TEST0000000005"
LANDLORD = "NL00TEST0000000006"


def payment(session: Session, number: str | None, name: str, amount: int, day: date) -> None:
    """One transaction with this counterparty."""
    make_transaction(
        session,
        counterparty_account=number,
        counterparty_name=name,
        amount_cents=amount,
        booking_date=day,
    )


def seed(session: Session) -> None:
    """Three payments to the bakery, a refund from it, rent, and a payment without account."""
    for day in (3, 10, 17):
        payment(session, BAKERY, "Bakker", -500, date(2026, 3, day))
    payment(session, BAKERY, "Bakker", 200, date(2026, 3, 20))
    payment(session, LANDLORD, "Verhuurder", -90000, date(2026, 4, 1))
    payment(session, None, "Pinautomaat", -1000, date(2026, 4, 2))
    session.commit()


def test_filter_on_counterparty_account(session: Session) -> None:
    seed(session)
    page = search_transactions(session, TransactionFilter(counterparty_account=BAKERY))
    assert page.totals.count == 4


def test_parameter_is_normalised() -> None:
    parsed = filter_from_params(QueryParams("tegenrekening=nl00 test 0000 0000 05"))
    assert parsed.search.counterparty_account == BAKERY
    assert filter_from_params(QueryParams("tegenrekening=")).search == TransactionFilter()


def test_description_names_the_account() -> None:
    phrases = describe_filter(TransactionFilter(counterparty_account=BAKERY), Names({}, {}))
    assert phrases == [f"tegenrekening {BAKERY}"]


def test_overview_counts_and_sums_per_account(session: Session) -> None:
    seed(session)
    bakery, landlord = counterparty_accounts(session)
    assert (bakery.account_number, bakery.name, bakery.transaction_count) == (BAKERY, "Bakker", 4)
    assert (bakery.income_cents, bakery.expense_cents) == (200, -1500)
    assert (landlord.account_number, landlord.last_date) == (LANDLORD, date(2026, 4, 1))


def test_overview_sorts_and_searches(session: Session) -> None:
    seed(session)
    by_expenses = counterparty_accounts(session, AccountQuery(order=AccountSort.EXPENSES))
    assert [item.account_number for item in by_expenses] == [LANDLORD, BAKERY]
    found = counterparty_accounts(session, AccountQuery("verhuur"))
    assert [item.account_number for item in found] == [LANDLORD]
    assert counterparty_accounts(session, AccountQuery("0006")) == found
    assert len(counterparty_accounts(session, AccountQuery(limit=1))) == 1


def test_overview_marks_own_accounts(session: Session) -> None:
    seed(session)
    make_account(session, LANDLORD)
    session.commit()
    flags = {item.account_number: item.is_own for item in counterparty_accounts(session)}
    assert flags == {BAKERY: False, LANDLORD: True}


def test_overview_page_links_to_transactions(client: TestClient, session: Session) -> None:
    seed(session)
    page = client.get("/transacties/tegenrekeningen?sorteer=naam")
    assert page.status_code == 200
    assert f'href="/transacties?tegenrekening={BAKERY}"' in page.text
    assert page.text.index(BAKERY) < page.text.index(LANDLORD)
    searched = client.get("/transacties/tegenrekeningen?zoek=bakker&sorteer=onzin")
    assert LANDLORD not in searched.text


def test_transaction_list_filters_and_suggests(client: TestClient, session: Session) -> None:
    seed(session)
    page = client.get(f"/transacties?tegenrekening={BAKERY}")
    assert 'Gevonden</span><span class="tile-value">4' in page.text
    assert f'<option value="{BAKERY}">Bakker · 4' in page.text
    assert 'href="/transacties/tegenrekeningen"' in page.text


def test_bulk_label_by_counterparty_account(client: TestClient, session: Session) -> None:
    seed(session)
    form = {
        "actie": "toevoegen",
        "label_name": "Brood",
        "filter_query": f"tegenrekening={BAKERY}",
        "scope": "alle",
    }
    done = client.post("/transacties/bulk/uitvoeren", data=form, follow_redirects=True)
    assert "is toegevoegd aan 4 transacties" in done.text


def test_detail_page_links_to_the_account(client: TestClient, session: Session) -> None:
    transaction = make_transaction(session, counterparty_account=BAKERY)
    session.commit()
    page = client.get(f"/transacties/{transaction.id}")
    assert f'href="/transacties?tegenrekening={BAKERY}"' in page.text


def label_bakery(session: Session, count: int) -> None:
    """Give the first `count` bakery transactions a label."""
    label = make_label(session, "Brood")
    for transaction in session.scalars(
        select(Transaction).where(Transaction.counterparty_account == BAKERY).limit(count)
    ):
        attach(session, transaction, label)
    session.commit()


def test_overview_counts_unlabeled_transactions(session: Session) -> None:
    seed(session)
    label_bakery(session, 3)
    counts = {item.account_number: item.unlabeled_count for item in counterparty_accounts(session)}
    assert counts == {BAKERY: 1, LANDLORD: 1}
    by_unlabeled = counterparty_accounts(session, AccountQuery(order=AccountSort.UNLABELED))
    assert by_unlabeled[0].unlabeled_count == 1


def test_overview_without_label_leaves_out_fully_labelled_accounts(session: Session) -> None:
    seed(session)
    label_bakery(session, 4)
    found = counterparty_accounts(session, AccountQuery(unlabeled_only=True))
    assert [item.account_number for item in found] == [LANDLORD]


def test_overview_page_without_label_links_to_unlabeled_transactions(
    client: TestClient, session: Session
) -> None:
    seed(session)
    label_bakery(session, 4)
    page = client.get("/transacties/tegenrekeningen?zonder_label=1")
    assert BAKERY not in page.text
    assert f"/transacties?tegenrekening={LANDLORD}&amp;zonder_label=1" in page.text
    label_bakery_all = client.get("/transacties/tegenrekeningen?zonder_label=1&zoek=bakker")
    assert "Geen tegenrekeningen gevonden." in label_bakery_all.text


UNLABELED_BAKERY = {
    "actie": "toevoegen",
    "filter_query": f"tegenrekening={BAKERY}&zonder_label=1",
    "scope": "alle",
}


def test_two_labels_at_once_on_transactions_without_label(
    client: TestClient, session: Session
) -> None:
    seed(session)
    form = {**UNLABELED_BAKERY, "label_name": "Brood, Bakker , brood"}
    confirm = client.post("/transacties/bulk", data=form)
    assert "Deze labels toevoegen aan de 4 gevonden transacties" in confirm.text
    assert confirm.text.count("(nieuw label)") == 2
    done = client.post("/transacties/bulk/uitvoeren", data=form, follow_redirects=True)
    assert (
        "Labels &#39;Brood&#39; en &#39;Bakker&#39; zijn toegevoegd aan 4 transacties." in done.text
    )
    assert "nog een label bij kunt zetten" in done.text
    assert 'Gevonden</span><span class="tile-value">4' in done.text
    assert all(
        item.unlabeled_count == 0 for item in counterparty_accounts(session, AccountQuery("bakker"))
    )


def test_follow_up_list_keeps_the_search_but_swaps_the_without_label_filter(
    client: TestClient, session: Session
) -> None:
    seed(session)
    form = {
        "actie": "toevoegen",
        "label_name": "Brood",
        "filter_query": f"tegenrekening={BAKERY}&zonder_label=1",
    }
    response = client.post("/transacties/bulk/uitvoeren", data=form, follow_redirects=False)
    location = response.headers["location"]
    assert f"tegenrekening={BAKERY}" in location
    assert "zonder_label" not in location
    assert "label=" in location and "vervolg=1" in location


def test_removing_two_labels_at_once(client: TestClient, session: Session) -> None:
    seed(session)
    label_bakery(session, 4)
    second = make_label(session, "Bakker")
    for transaction in session.scalars(
        select(Transaction).where(Transaction.counterparty_account == BAKERY)
    ):
        attach(session, transaction, second)
    session.commit()
    form = {
        "actie": "verwijderen",
        "label_name": "Brood, Bakker",
        "filter_query": "label=1&label=2",
    }
    done = client.post("/transacties/bulk/uitvoeren", data=form, follow_redirects=True)
    assert "zijn verwijderd van 4 transacties" in done.text
    assert counterparty_accounts(session, AccountQuery("bakker"))[0].unlabeled_count == 4
    unknown = {**form, "label_name": "Brood, Bestaat niet"}
    refused = client.post("/transacties/bulk/uitvoeren", data=unknown, follow_redirects=True)
    assert "Dat label bestaat niet" in refused.text
