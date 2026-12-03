"""Tests for the accounts page."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, Transaction
from tests.factories import dutch_iban, make_transaction

NN_SAVINGS = dutch_iban("NNBA", "0123456789")


def seed_nn_transfers(session: Session) -> None:
    """Two transfers to an NN account that is not known yet."""
    for amount in (-100000, -50000):
        make_transaction(session, counterparty_account=NN_SAVINGS, amount_cents=amount)
    session.commit()


def test_page_lists_suggestions(client: TestClient, session: Session) -> None:
    seed_nn_transfers(session)
    response = client.get("/rekeningen")
    assert response.status_code == 200
    assert NN_SAVINGS in response.text
    assert "Nationale-Nederlanden" in response.text


def test_mark_suggestion_as_own_account(client: TestClient, session: Session) -> None:
    seed_nn_transfers(session)
    form = {"account_number": NN_SAVINGS, "account_type": "savings", "name": "NN"}
    response = client.post("/rekeningen", data=form)
    assert "2 transacties zijn nu een interne overboeking" in response.text
    session.expire_all()
    rows = session.execute(select(Transaction.origin, Transaction.is_internal_transfer)).all()
    assert sorted(rows) == [("import", True), ("import", True), ("mirror", True), ("mirror", True)]


def test_invalid_iban_shows_error(client: TestClient) -> None:
    form = {"account_number": "NL92ABNA0417164300", "account_type": "savings"}
    response = client.post("/rekeningen", data=form)
    assert response.status_code == 400
    assert "geen geldig IBAN" in response.text


def test_rename_and_delete_manual_account(client: TestClient, session: Session) -> None:
    client.post("/rekeningen", data={"account_number": NN_SAVINGS, "account_type": "savings"})
    account = session.scalars(select(Account)).one()
    saved = client.post(
        f"/rekeningen/{account.id}", data={"name": "Deposito", "account_type": "deposit"}
    )
    assert "De rekening is opgeslagen." in saved.text
    deleted = client.post(f"/rekeningen/{account.id}/verwijderen")
    assert "De rekening is verwijderd" in deleted.text
    session.expire_all()
    assert session.scalars(select(Account)).all() == []


def test_search_suggestions(client: TestClient, session: Session) -> None:
    seed_nn_transfers(session)
    make_transaction(session, counterparty_account="NL91ABNA0417164300")
    session.commit()
    response = client.get("/rekeningen", params={"zoek": "abna"})
    assert "NL91ABNA0417164300" in response.text
    assert NN_SAVINGS not in response.text
