"""Manual accounts: mirrors of transfers, bookings entered by hand (interest) and balances."""

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import ORIGIN_MANUAL, ORIGIN_MIRROR, Account, ImportBatch, Transaction
from app.main import create_app
from app.services.account_service import (
    AccountError,
    AccountInput,
    add_own_account,
    delete_manual_account,
)
from app.services.dashboard_service import period_summary
from app.services.import_service import delete_import_batch
from app.services.manual_account_service import (
    BookingInput,
    account_summary,
    add_manual_booking,
    delete_manual_booking,
)
from app.services.mirror_service import sync_manual_accounts
from app.services.period import custom_period
from app.services.transfer_service import mark_internal_transfers, set_internal_transfer
from app.services.wealth_service import wealth_on
from tests.factories import dutch_iban, make_account, make_transaction

NN_SAVINGS = dutch_iban("NNBA", "0123456789")


def transfer(session: Session, amount_cents: int, day: int = 15) -> Transaction:
    """A transfer between the imported checking account and the NN savings account."""
    return make_transaction(
        session,
        booking_date=date(2026, 1, day),
        amount_cents=amount_cents,
        counterparty_account=NN_SAVINGS,
        description="Sparen",
        balance_after_cents=500000 + amount_cents,
    )


def add_nn(session: Session) -> Account:
    """Register the NN savings account by hand."""
    account, _ = add_own_account(session, AccountInput(NN_SAVINGS, "NN Sparen", "savings"))
    return account


def bookings(session: Session, account: Account) -> list[tuple[str, int, int | None]]:
    """(origin, amount, balance) of the account's bookings in date order."""
    session.expire_all()
    query = (
        select(Transaction.origin, Transaction.amount_cents, Transaction.balance_after_cents)
        .where(Transaction.account_id == account.id)
        .order_by(Transaction.booking_date, Transaction.id)
    )
    return [(origin, amount, balance) for origin, amount, balance in session.execute(query)]


def interest(text: str = "12,34", day: str = "2026-01-31") -> BookingInput:
    """Form input for an interest booking."""
    return BookingInput(day, text, None)


def test_transfers_to_a_manual_account_are_mirrored(session: Session) -> None:
    transfer(session, -100000, day=10)
    transfer(session, 25000, day=20)
    account = add_nn(session)
    assert bookings(session, account) == [
        (ORIGIN_MIRROR, 100000, 100000),
        (ORIGIN_MIRROR, -25000, 75000),
    ]
    mirror = session.scalars(select(Transaction).where(Transaction.origin == ORIGIN_MIRROR)).first()
    assert mirror is not None
    assert mirror.is_internal_transfer
    assert (mirror.counterparty_name, mirror.description) == ("NL00TEST0000000001", "Sparen")


def test_syncing_again_adds_no_duplicates(session: Session) -> None:
    transfer(session, -100000)
    account = add_nn(session)
    mark_internal_transfers(session)
    sync_manual_accounts(session)
    assert len(bookings(session, account)) == 1


def test_later_transfers_get_a_mirror_too(session: Session) -> None:
    account = add_nn(session)
    transfer(session, -5000)
    mark_internal_transfers(session)
    assert bookings(session, account) == [(ORIGIN_MIRROR, 5000, 5000)]


def test_transfers_to_imported_accounts_are_not_mirrored(session: Session) -> None:
    make_account(session, NN_SAVINGS)
    transfer(session, -5000)
    mark_internal_transfers(session)
    assert session.scalar(select(Transaction).where(Transaction.origin == ORIGIN_MIRROR)) is None


def test_mirror_follows_the_internal_transfer_flag(session: Session) -> None:
    original = transfer(session, -5000)
    account = add_nn(session)
    set_internal_transfer(session, original.id, False)
    assert bookings(session, account) == []
    set_internal_transfer(session, original.id, True)
    assert bookings(session, account) == [(ORIGIN_MIRROR, 5000, 5000)]


def test_undoing_the_import_removes_its_mirrors(session: Session) -> None:
    transfer(session, -5000)
    account = add_nn(session)
    batch_id = session.scalars(select(ImportBatch.id)).one()
    delete_import_batch(session, batch_id)
    assert bookings(session, account) == []


def test_interest_raises_the_balance_and_counts_as_income(session: Session) -> None:
    transfer(session, -100000)
    account = add_nn(session)
    add_manual_booking(session, account.id, interest("12,34"))
    assert bookings(session, account) == [
        (ORIGIN_MIRROR, 100000, 100000),
        (ORIGIN_MANUAL, 1234, 101234),
    ]
    summary = period_summary(session, custom_period("2026-01-01", "2026-01-31"))
    assert summary.income_cents == 1234


def test_interest_without_description_is_called_rente(session: Session) -> None:
    account = add_nn(session)
    booking = add_manual_booking(session, account.id, interest())
    assert (booking.description, booking.counterparty_name) == ("Rente", "Nationale-Nederlanden")


def test_wealth_includes_the_manual_account(session: Session) -> None:
    transfer(session, -100000)
    account = add_nn(session)
    add_manual_booking(session, account.id, interest("10,00"))
    wealth = wealth_on(session, date(2026, 2, 1))
    assert wealth.total_cents == 400000 + 101000
    assert wealth.accounts_without_balance == 0


def test_summary_of_a_manual_account(session: Session) -> None:
    transfer(session, -100000, day=10)
    transfer(session, 30000, day=20)
    account = add_nn(session)
    add_manual_booking(session, account.id, interest("5,00"))
    summary = account_summary(session, account.id)
    assert summary.deposited_cents == 100000
    assert summary.withdrawn_cents == -30000
    assert summary.entered_cents == 500
    assert summary.balance_cents == 70500
    assert summary.booking_count == 3


def test_only_manual_bookings_can_be_deleted(session: Session) -> None:
    transfer(session, -5000)
    account = add_nn(session)
    booking = add_manual_booking(session, account.id, interest("1,00"))
    mirror_id = session.scalars(select(Transaction.id).where(Transaction.origin == ORIGIN_MIRROR))
    delete_manual_booking(session, account.id, mirror_id.one())
    delete_manual_booking(session, account.id, booking.id)
    assert bookings(session, account) == [(ORIGIN_MIRROR, 5000, 5000)]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (BookingInput("", "1,00", None), "datum"),
        (BookingInput("2026-01-31", "12.34", None), "bedrag"),
        (BookingInput("2026-01-31", "0", None), "niet 0"),
    ],
)
def test_invalid_bookings_are_refused(session: Session, data: BookingInput, message: str) -> None:
    account = add_nn(session)
    with pytest.raises(AccountError, match=message):
        add_manual_booking(session, account.id, data)


def test_bookings_on_imported_accounts_are_refused(session: Session) -> None:
    account = make_account(session)
    with pytest.raises(AccountError):
        add_manual_booking(session, account.id, interest())


def test_deleting_the_account_removes_its_bookings(session: Session) -> None:
    original = transfer(session, -5000)
    account = add_nn(session)
    add_manual_booking(session, account.id, interest())
    delete_manual_account(session, account.id)
    session.expire_all()
    remaining = session.scalars(select(Transaction)).all()
    assert [row.id for row in remaining] == [original.id]
    assert remaining[0].is_internal_transfer is False


def test_account_page_shows_bookings(client: TestClient, session: Session) -> None:
    transfer(session, -100000)
    session.commit()
    client.post("/rekeningen", data={"account_number": NN_SAVINGS, "account_type": "savings"})
    account = session.scalars(select(Account).where(Account.is_manual)).one()
    added = client.post(
        f"/rekeningen/{account.id}/boekingen",
        data={"booking_date": "2026-01-31", "amount": "12,34", "description": "Rente 2026"},
    )
    assert "De boeking is toegevoegd." in added.text
    assert "Rente 2026" in added.text
    assert "€ 1.012,34" in added.text
    assert "Overboeking van NL00TEST0000000001" in added.text


def test_account_page_shows_form_errors(client: TestClient, session: Session) -> None:
    client.post("/rekeningen", data={"account_number": NN_SAVINGS, "account_type": "savings"})
    account = session.scalars(select(Account)).one()
    response = client.post(
        f"/rekeningen/{account.id}/boekingen",
        data={"booking_date": "2026-01-31", "amount": "veel"},
    )
    assert response.status_code == 400
    assert "Vul een bedrag in" in response.text
    assert 'value="veel"' in response.text


def test_delete_booking_via_page(client: TestClient, session: Session) -> None:
    account = add_nn(session)
    booking = add_manual_booking(session, account.id, interest())
    response = client.post(f"/rekeningen/{account.id}/boekingen/{booking.id}/verwijderen")
    assert "De boeking is verwijderd." in response.text
    assert bookings(session, account) == []


def test_imported_account_has_no_booking_page(client: TestClient, session: Session) -> None:
    account = make_account(session)
    session.commit()
    assert client.get(f"/rekeningen/{account.id}").status_code == 404


def test_mirror_detail_links_to_the_original(client: TestClient, session: Session) -> None:
    original = transfer(session, -5000)
    add_nn(session)
    mirror = session.scalars(select(Transaction).where(Transaction.origin == ORIGIN_MIRROR)).one()
    response = client.get(f"/transacties/{mirror.id}")
    assert f'href="/transacties/{original.id}"' in response.text
    assert "Originele regel uit het bankbestand" not in response.text


def test_app_start_mirrors_accounts_added_before_mirrors_existed(
    db_path: Path, session: Session
) -> None:
    transfer(session, -5000)
    session.add(
        Account(institution="NN", account_number=NN_SAVINGS, account_type="savings", is_manual=True)
    )
    session.commit()
    create_app(Settings(db_path=db_path))
    session.expire_all()
    origins = session.scalars(select(Transaction.origin).order_by(Transaction.id)).all()
    assert origins == ["import", "mirror"]
