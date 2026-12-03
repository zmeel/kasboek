"""Valuations of investment accounts: from a DEGIRO portfolio export or a total by hand.

A valuation stores the value of the positions only (without cash), because the cash is
already known from the imported balance. See positions for how they are used.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.db.models import VALUATION_MANUAL, VALUATION_PORTFOLIO, Account, AccountValuation
from app.importers.degiro_portfolio import read_portfolio
from app.money import parse_amount
from app.services.wealth_service import cash_balances_on

INVESTMENT_TYPE = "investment"


class ValuationError(ValueError):
    """Invalid valuation input; the message is shown to the user."""


@dataclass(frozen=True)
class ValuationOverview:
    """A valuation with the imported cash on its date."""

    valuation: AccountValuation
    cash_cents: int | None

    @property
    def total_cents(self) -> int:
        """Value of the account on that date: positions plus cash."""
        return self.valuation.positions_value_cents + (self.cash_cents or 0)


def investment_account(session: Session, account_id: int) -> Account:
    """The imported investment account; raises ValuationError for any other account."""
    account = session.get(Account, account_id)
    if account is None or account.is_manual or account.account_type != INVESTMENT_TYPE:
        raise ValuationError("Waarderingen kunnen alleen bij een geïmporteerde beleggingsrekening.")
    return account


def save_portfolio_valuation(
    session: Session, account_id: int, day_text: str, content: bytes
) -> AccountValuation:
    """Store the positions of a DEGIRO portfolio export as the valuation of that day."""
    investment_account(session, account_id)
    day = validated_day(day_text)
    try:
        snapshot = read_portfolio(content)
    except ValueError as error:
        raise ValuationError(str(error)) from error
    values: dict[str, int | None] = {
        "positions_value_cents": snapshot.positions_cents,
        "reported_cash_cents": snapshot.cash_cents,
    }
    return store_valuation(session, account_id, day, VALUATION_PORTFOLIO, values)


def save_total_valuation(
    session: Session, account_id: int, day_text: str, total_text: str
) -> AccountValuation:
    """Store a total account value entered by hand; the positions are total minus cash."""
    investment_account(session, account_id)
    day = validated_day(day_text)
    total = validated_total(total_text)
    cash = cash_balances_on(session, day).get(account_id, 0)
    values: dict[str, int | None] = {
        "positions_value_cents": total - cash,
        "reported_cash_cents": None,
    }
    return store_valuation(session, account_id, day, VALUATION_MANUAL, values)


def store_valuation(
    session: Session, account_id: int, day: date, source: str, values: dict[str, int | None]
) -> AccountValuation:
    """Insert the valuation, or replace the one of the same account and date."""
    statement = sqlite_insert(AccountValuation).values(
        account_id=account_id, valuation_date=day, source=source, **values
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=["account_id", "valuation_date"],
            set_={"source": source, **values},
        )
    )
    session.commit()
    query = select(AccountValuation).where(
        AccountValuation.account_id == account_id, AccountValuation.valuation_date == day
    )
    return session.scalars(query.execution_options(populate_existing=True)).one()


def valuation_overviews(session: Session, account_id: int) -> list[ValuationOverview]:
    """All valuations of the account, newest first, with the cash on their date."""
    query = (
        select(AccountValuation)
        .where(AccountValuation.account_id == account_id)
        .order_by(AccountValuation.valuation_date.desc())
    )
    return [
        ValuationOverview(
            valuation, cash_balances_on(session, valuation.valuation_date).get(account_id)
        )
        for valuation in session.scalars(query)
    ]


def delete_valuation(session: Session, account_id: int, valuation_id: int) -> None:
    """Remove one valuation of the account."""
    session.execute(
        delete(AccountValuation).where(
            AccountValuation.id == valuation_id, AccountValuation.account_id == account_id
        )
    )
    session.commit()


def validated_day(text: str) -> date:
    """The valuation date from the form (YYYY-MM-DD); not in the future."""
    try:
        day = date.fromisoformat(text.strip())
    except ValueError:
        raise ValuationError("Vul een geldige datum in.") from None
    if day > date.today():
        raise ValuationError("De datum mag niet in de toekomst liggen.")
    return day


def validated_total(text: str) -> int:
    """The total value in cents; zero or more."""
    try:
        cents = parse_amount(text)
    except ValueError:
        raise ValuationError("Vul een bedrag in zoals 12.345,67.") from None
    if cents < 0:
        raise ValuationError("De waarde kan niet negatief zijn.")
    return cents
