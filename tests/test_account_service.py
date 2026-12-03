"""Tests for accounts: overview, own accounts added by hand and suggestions."""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, Transaction
from app.services.account_service import (
    AccountError,
    AccountInput,
    account_overviews,
    add_own_account,
    delete_manual_account,
    last_in_chain,
    suggest_own_accounts,
    update_account,
)
from app.services.import_service import delete_import_batch, run_import
from tests.factories import dutch_iban, make_transaction
from tests.helpers import fixture_bytes

NN_SAVINGS = dutch_iban("NNBA", "0123456789")


def to_nn(session: Session, amount_cents: int = -100000) -> Transaction:
    """A transfer from the checking account to the NN savings account."""
    return make_transaction(
        session,
        description="XXXXXX/XXXXX",
        counterparty_account=NN_SAVINGS,
        amount_cents=amount_cents,
    )


def test_adding_nn_account_marks_past_transfers_as_internal(session: Session) -> None:
    transfers = [to_nn(session), to_nn(session, 50000)]
    other = make_transaction(session, counterparty_account="NL91ABNA0417164300")
    session.commit()
    account, newly_internal = add_own_account(
        session, AccountInput(NN_SAVINGS, "NN Sparen", "savings")
    )
    assert newly_internal == 2
    assert account.institution == "Nationale-Nederlanden"
    assert account.is_manual
    for transaction in [*transfers, other]:
        session.refresh(transaction)
    assert [t.is_internal_transfer for t in transfers] == [True, True]
    assert other.is_internal_transfer is False


def test_account_number_is_normalised_and_checked(session: Session) -> None:
    spaced = " ".join(NN_SAVINGS[i : i + 4] for i in range(0, len(NN_SAVINGS), 4)).lower()
    account, _ = add_own_account(session, AccountInput(spaced, None, "deposit"))
    assert account.account_number == NN_SAVINGS
    with pytest.raises(AccountError, match="al bekend"):
        add_own_account(session, AccountInput(NN_SAVINGS, None, "savings"))
    with pytest.raises(AccountError, match="geen geldig IBAN"):
        add_own_account(session, AccountInput("NL92ABNA0417164300", None, "savings"))
    with pytest.raises(AccountError, match="soort"):
        add_own_account(session, AccountInput("NL91ABNA0417164300", None, "spaarpot"))


def test_deleting_manual_account_makes_transfers_count_again(session: Session) -> None:
    transfer = to_nn(session)
    account, _ = add_own_account(session, AccountInput(NN_SAVINGS, None, "savings"))
    delete_manual_account(session, account.id)
    session.refresh(transfer)
    assert transfer.is_internal_transfer is False


def test_imported_accounts_cannot_be_deleted_here(session: Session) -> None:
    run_import(session, "ing.csv", fixture_bytes("ing_checking_jan_feb.csv"))
    account = session.scalars(select(Account)).one()
    with pytest.raises(AccountError):
        delete_manual_account(session, account.id)


def test_undoing_an_import_keeps_manual_accounts(session: Session) -> None:
    batch = run_import(session, "ing.csv", fixture_bytes("ing_checking_jan_feb.csv"))
    add_own_account(session, AccountInput(NN_SAVINGS, "NN", "savings"))
    delete_import_batch(session, batch.id)
    assert session.scalars(select(Account.account_number)).all() == [NN_SAVINGS]


def test_rename_and_change_type(session: Session) -> None:
    account, _ = add_own_account(session, AccountInput(NN_SAVINGS, None, "savings"))
    update_account(session, account.id, "  NN  Deposito 2027 ", "deposit")
    assert (account.name, account.account_type) == ("NN Deposito 2027", "deposit")


def test_suggestions_exclude_known_accounts_and_can_be_searched(session: Session) -> None:
    to_nn(session)
    to_nn(session)
    make_transaction(session, counterparty_account="NL91ABNA0417164300", counterparty_name="Winkel")
    session.commit()
    suggestions = suggest_own_accounts(session)
    assert [s.account_number for s in suggestions] == [NN_SAVINGS, "NL91ABNA0417164300"]
    assert suggestions[0].institution == "Nationale-Nederlanden"
    assert [s.account_number for s in suggest_own_accounts(session, "nnba")] == [NN_SAVINGS]
    add_own_account(session, AccountInput(NN_SAVINGS, None, "savings"))
    assert [s.account_number for s in suggest_own_accounts(session)] == ["NL91ABNA0417164300"]


def test_overview_shows_closing_balance_of_imported_account(session: Session) -> None:
    run_import(session, "ing.csv", fixture_bytes("ing_checking_jan_feb.csv"))
    overview = account_overviews(session)[0]
    assert (overview.transaction_count, overview.last_date) == (6, date(2026, 2, 15))
    assert overview.balance_cents == 294550


@pytest.mark.parametrize(
    "movements",
    [
        [(-250, 45000), (-250, 45250)],  # newest first, as ING exports
        [(-250, 45250), (-250, 45000)],  # oldest first
    ],
)
def test_closing_balance_ignores_order_within_a_day(movements: list[tuple[int, int]]) -> None:
    assert last_in_chain(movements) == 45000
