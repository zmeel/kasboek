"""Tests for balances on a day and at the end of every month."""

from datetime import date

from sqlalchemy.orm import Session

from app.db.models import Account
from app.services.wealth_service import balances_on, carry_forward, month_end_balances, wealth_on
from tests.factories import make_account, make_transaction

JAN, FEB, MAR, APR = (date(2026, month, 1) for month in range(1, 5))


def booking(session: Session, account: Account, day: date, amount: int, balance: int) -> None:
    """A transaction with its balance after."""
    make_transaction(
        session, account=account, booking_date=day, amount_cents=amount, balance_after_cents=balance
    )


def test_balance_on_a_day_uses_the_last_transaction_up_to_it(session: Session) -> None:
    account = make_account(session)
    booking(session, account, date(2026, 1, 10), 1000, 11000)
    booking(session, account, date(2026, 1, 20), -500, 10500)
    assert balances_on(session, date(2026, 1, 15)) == {account.id: 11000}
    assert balances_on(session, date(2026, 1, 9)) == {}


def test_order_within_a_day_does_not_matter(session: Session) -> None:
    account = make_account(session)
    booking(session, account, date(2026, 1, 10), -200, 9600)  # second of the day
    booking(session, account, date(2026, 1, 10), -200, 9800)  # first of the day
    assert balances_on(session, date(2026, 1, 10)) == {account.id: 9600}


def test_wealth_adds_accounts_and_counts_those_without_balance(session: Session) -> None:
    checking = make_account(session)
    savings = make_account(session, "T1234567")
    make_account(session, "NL00TEST0000000002")  # no transactions
    booking(session, checking, date(2026, 1, 10), -100, 900)
    booking(session, savings, date(2026, 1, 12), 100, 5100)
    wealth = wealth_on(session, date(2026, 1, 31))
    assert (wealth.total_cents, wealth.accounts_without_balance) == (6000, 1)


def test_month_end_balances_carry_over_quiet_months(session: Session) -> None:
    account = make_account(session)
    booking(session, account, date(2025, 12, 5), 100, 1000)
    booking(session, account, date(2026, 2, 5), 100, 1100)
    series = month_end_balances(session, [JAN, FEB, MAR], date(2026, 3, 31))
    assert series.lines[0].balances == [1000, 1100, 1100]
    assert series.totals == [1000, 1100, 1100]


def test_month_end_balances_stop_at_the_period_end(session: Session) -> None:
    account = make_account(session)
    booking(session, account, date(2026, 1, 5), 100, 1000)
    booking(session, account, date(2026, 1, 25), 100, 1100)
    series = month_end_balances(session, [JAN], date(2026, 1, 15))
    assert series.lines[0].balances == [1000]


def test_account_starts_counting_at_its_first_transaction(session: Session) -> None:
    checking = make_account(session)
    savings = make_account(session, "T1234567")
    booking(session, checking, date(2026, 1, 5), 100, 1000)
    booking(session, savings, date(2026, 2, 5), 100, 5000)
    series = month_end_balances(session, [JAN, FEB], date(2026, 2, 28))
    assert [line.balances for line in series.lines] == [[1000, 1000], [None, 5000]]
    assert series.totals == [1000, 6000]


def test_accounts_without_balance_in_the_period_are_left_out(session: Session) -> None:
    account = make_account(session)
    booking(session, account, date(2026, 5, 5), 100, 1000)
    series = month_end_balances(session, [JAN, FEB], date(2026, 2, 28))
    assert series.lines == []
    assert series.totals == [None, None]


def test_carry_forward_starts_from_the_latest_earlier_month() -> None:
    by_month = {date(2025, 11, 1): 1, date(2025, 12, 1): 2, MAR: 3}
    assert carry_forward(by_month, [JAN, FEB, MAR, APR]) == [2, 2, 3, 3]
