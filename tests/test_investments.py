"""Investment accounts: import, internal flags, alias numbers, valuations and wealth."""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, AccountValuation, Transaction
from app.importers.degiro_portfolio import read_portfolio
from app.services.account_service import (
    AccountError,
    account_overviews,
    suggest_own_accounts,
    update_account,
)
from app.services.import_service import delete_import_batch, preview_import, run_import
from app.services.positions import InvestmentHistory
from app.services.valuation_service import (
    ValuationError,
    delete_valuation,
    save_portfolio_valuation,
    save_total_valuation,
    valuation_overviews,
)
from app.services.wealth_service import balances_on, month_end_balances
from tests.factories import make_account, make_transaction
from tests.helpers import fixture_bytes

CASH = 51770
BOUGHT = 50000 - 11000
PORTFOLIO_POSITIONS = 76000
FLATEX_IBAN = "NL00TEST0000000009"


def import_degiro(session: Session) -> Account:
    """Import the synthetic DEGIRO fixture and return its account."""
    run_import(session, "Account.csv", fixture_bytes("degiro_account.csv"))
    return session.scalars(select(Account).where(Account.institution == "DEGIRO")).one()


def flags(session: Session, account: Account) -> dict[str, bool]:
    """is_internal_transfer per transaction type."""
    query = select(Transaction.transaction_type, Transaction.is_internal_transfer).where(
        Transaction.account_id == account.id
    )
    return {kind or "": internal for kind, internal in session.execute(query)}


def test_import_creates_an_investment_account(session: Session) -> None:
    account = import_degiro(session)
    assert (account.account_number, account.account_type, account.name) == (
        "DEGIRO",
        "investment",
        "DEGIRO",
    )
    assert session.scalar(select(Transaction.id).where(Transaction.currency != "EUR")) is None


def test_internal_flags_from_the_file_survive_transfer_detection(session: Session) -> None:
    account = import_degiro(session)
    kinds = flags(session, account)
    assert kinds["Aankoop effecten"] and kinds["Storting"] and kinds["Valutawissel"]
    assert not kinds["Dividend"] and not kinds["Kosten"]


def test_preview_counts_skipped_rows(session: Session) -> None:
    preview = preview_import(session, "Account.csv", fixture_bytes("degiro_account.csv"))
    assert (preview.rows_total, preview.rows_new, preview.rows_skipped) == (15, 11, 3)
    assert len(preview.errors) == 1


def test_reimport_finds_duplicates(session: Session) -> None:
    import_degiro(session)
    preview = preview_import(session, "kopie.csv", fixture_bytes("degiro_account.csv") + b"\n")
    assert (preview.rows_new, preview.rows_duplicate) == (0, 11)


def test_balance_without_valuation_uses_the_purchase_price(session: Session) -> None:
    account = import_degiro(session)
    overview = next(item for item in account_overviews(session) if item.account == account)
    assert (overview.balance_cents, overview.positions_cents) == (CASH + BOUGHT, BOUGHT)


def test_alias_number_makes_transfers_internal(session: Session) -> None:
    account = import_degiro(session)
    deposit = make_transaction(session, counterparty_account=FLATEX_IBAN, amount_cents=-100000)
    session.commit()
    assert [item.account_number for item in suggest_own_accounts(session)] == [FLATEX_IBAN]
    update_account(session, account.id, "DEGIRO", "investment", "nl00 test 0000 0000 09")
    session.refresh(deposit)
    assert account.alias_number == FLATEX_IBAN
    assert deposit.is_internal_transfer
    assert suggest_own_accounts(session) == []


def test_alias_number_must_be_unique(session: Session) -> None:
    account = import_degiro(session)
    other = make_account(session)
    with pytest.raises(AccountError, match="andere rekening"):
        update_account(session, account.id, None, "investment", other.account_number)


def test_portfolio_export_totals() -> None:
    snapshot = read_portfolio(fixture_bytes("degiro_portfolio.csv"))
    assert (snapshot.positions_cents, snapshot.cash_cents, snapshot.position_count) == (
        PORTFOLIO_POSITIONS,
        CASH,
        2,
    )


def test_portfolio_export_with_english_header() -> None:
    snapshot = read_portfolio(fixture_bytes("degiro_portfolio_english_header.csv"))
    assert (snapshot.positions_cents, snapshot.cash_cents) == (PORTFOLIO_POSITIONS, CASH)


def test_other_files_are_no_portfolio() -> None:
    with pytest.raises(ValueError, match="geen DEGIRO portefeuille"):
        read_portfolio(fixture_bytes("degiro_account.csv"))


def test_portfolio_valuation_sets_the_positions(session: Session) -> None:
    account = import_degiro(session)
    content = fixture_bytes("degiro_portfolio.csv")
    save_portfolio_valuation(session, account.id, "2026-02-12", content)
    again = save_portfolio_valuation(session, account.id, "2026-02-12", content)
    assert again.reported_cash_cents == CASH
    [overview] = valuation_overviews(session, account.id)
    assert (overview.cash_cents, overview.total_cents) == (CASH, CASH + PORTFOLIO_POSITIONS)
    assert balances_on(session, date(2026, 2, 12))[account.id] == CASH + PORTFOLIO_POSITIONS


def test_total_valuation_subtracts_the_cash(session: Session) -> None:
    account = import_degiro(session)
    valuation = save_total_valuation(session, account.id, "2026-02-12", "2.000,00")
    assert valuation.positions_value_cents == 200000 - CASH
    delete_valuation(session, account.id, valuation.id)
    assert valuation_overviews(session, account.id) == []


@pytest.mark.parametrize(
    ("day", "total", "message"),
    [
        ("morgen", "1", "geldige datum"),
        ("2999-01-01", "1", "toekomst"),
        ("2026-01-01", "-1", "negatief"),
    ],
)
def test_invalid_valuations_are_refused(
    session: Session, day: str, total: str, message: str
) -> None:
    account = import_degiro(session)
    with pytest.raises(ValuationError, match=message):
        save_total_valuation(session, account.id, day, total)


def test_only_imported_investment_accounts_get_valuations(session: Session) -> None:
    checking = make_account(session)
    with pytest.raises(ValuationError, match="beleggingsrekening"):
        save_total_valuation(session, checking.id, "2026-01-01", "1")


def test_positions_follow_trades_after_a_valuation() -> None:
    history = InvestmentHistory(
        valuations=[(date(2026, 3, 1), 10000)],
        trades=[(date(2026, 2, 1), 9000), (date(2026, 3, 5), 2000), (date(2026, 3, 9), -500)],
    )
    assert history.positions_on(date(2026, 1, 31)) is None
    assert history.positions_on(date(2026, 2, 15)) == 9000
    assert history.positions_on(date(2026, 3, 1)) == 10000
    assert history.positions_on(date(2026, 3, 6)) == 12000
    assert history.positions_on(date(2026, 3, 31)) == 11500


def test_purchase_price_is_never_negative() -> None:
    history = InvestmentHistory(valuations=[], trades=[(date(2026, 2, 1), -100)])
    assert history.positions_on(date(2026, 2, 1)) == 0


def test_month_end_wealth_includes_positions(session: Session) -> None:
    account = import_degiro(session)
    save_portfolio_valuation(
        session, account.id, "2026-02-12", fixture_bytes("degiro_portfolio.csv")
    )
    series = month_end_balances(session, [date(2026, 1, 1), date(2026, 2, 1)], date(2026, 2, 28))
    [line] = series.lines
    january_cash = 50770
    assert line.balances == [january_cash + 50000, CASH + PORTFOLIO_POSITIONS]


def test_undoing_the_import_keeps_an_account_with_valuations(session: Session) -> None:
    account = import_degiro(session)
    save_total_valuation(session, account.id, "2026-02-12", "1.000,00")
    batch_id = session.scalar(select(Transaction.import_batch_id))
    assert batch_id is not None
    delete_import_batch(session, batch_id)
    assert session.get(Account, account.id) is not None
    assert session.scalar(select(AccountValuation.id)) is not None


def test_value_page(client: TestClient, session: Session) -> None:
    account = import_degiro(session)
    page = client.get(f"/rekeningen/{account.id}/waarde")
    assert page.status_code == 200
    assert "Nog geen waarderingen." in page.text
    files = {"file": ("Portfolio.csv", fixture_bytes("degiro_portfolio.csv"), "text/csv")}
    data = {"valuation_date": "2026-02-12"}
    saved = client.post(f"/rekeningen/{account.id}/waarde/portefeuille", data=data, files=files)
    assert "De waardering is opgeslagen." in saved.text
    assert "Portefeuille-export" in saved.text
    wrong = {"valuation_date": "2026-02-12", "total": "abc"}
    refused = client.post(f"/rekeningen/{account.id}/waarde/totaal", data=wrong)
    assert refused.status_code == 400


def test_value_page_only_for_investment_accounts(client: TestClient, session: Session) -> None:
    checking = make_account(session)
    session.commit()
    assert client.get(f"/rekeningen/{checking.id}/waarde").status_code == 404


def test_accounts_page_links_to_value_and_has_alias_field(
    client: TestClient, session: Session
) -> None:
    account = import_degiro(session)
    page = client.get("/rekeningen")
    assert f'href="/rekeningen/{account.id}/waarde"' in page.text
    assert 'name="alias_number"' in page.text
    assert "beleggingen" in page.text
    form = {"name": "DEGIRO", "account_type": "investment", "alias_number": FLATEX_IBAN}
    saved = client.post(f"/rekeningen/{account.id}", data=form, follow_redirects=True)
    assert f'value="{FLATEX_IBAN}"' in saved.text


def test_import_preview_shows_skipped_rows(client: TestClient) -> None:
    files = {"file": ("Account.csv", fixture_bytes("degiro_account.csv"), "text/csv")}
    page = client.post("/importeren", files=files)
    assert "DEGIRO rekeningoverzicht" in page.text
    assert "Overgeslagen" in page.text
    assert "nog niet omgerekend naar euro" in page.text
