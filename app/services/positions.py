"""Value of the investments (positions) of investment accounts on any day.

The cash of an investment account comes from its imported balance; the shares do not.
Their value is known on the days of a valuation (see valuation_service). Between
valuations, buying shares adds what was paid and selling subtracts what was received:

    positions(day) = latest valuation on or before day + net bought after it up to day

Before the first valuation the net amount bought so far (the purchase price) is used.
Accounts without valuations and without trades have no positions (None).
"""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AccountValuation, Transaction
from app.importers.base import TRADE_TYPES


@dataclass(frozen=True)
class InvestmentHistory:
    """Valuations and daily net buying of one account, both sorted by date."""

    valuations: list[tuple[date, int]]
    trades: list[tuple[date, int]]

    def positions_on(self, day: date) -> int | None:
        """Value of the positions at the end of the day; None if nothing is known yet."""
        index = bisect_right(self.valuations, day, key=lambda item: item[0])
        if index > 0:
            valuation_day, value = self.valuations[index - 1]
            return value + self.bought_between(valuation_day, day)
        if not self.trades or self.trades[0][0] > day:
            return None
        return max(0, self.bought_between(None, day))

    def bought_between(self, after: date | None, until: date) -> int:
        """Net amount paid for shares after `after` (exclusive) up to `until` (inclusive)."""
        return sum(
            amount for day, amount in self.trades if (after is None or day > after) and day <= until
        )


def investment_histories(session: Session) -> dict[int, InvestmentHistory]:
    """History per account that has valuations or trades."""
    valuations = valuations_by_account(session)
    trades = trades_by_account(session)
    return {
        account_id: InvestmentHistory(valuations.get(account_id, []), trades.get(account_id, []))
        for account_id in valuations.keys() | trades.keys()
    }


def positions_on(session: Session, day: date) -> dict[int, int]:
    """Value of the positions per account at the end of the day, where known."""
    values = {
        account_id: history.positions_on(day)
        for account_id, history in investment_histories(session).items()
    }
    return {account_id: value for account_id, value in values.items() if value is not None}


def valuations_by_account(session: Session) -> dict[int, list[tuple[date, int]]]:
    """(date, positions value) of every valuation, per account, oldest first."""
    query = select(
        AccountValuation.account_id,
        AccountValuation.valuation_date,
        AccountValuation.positions_value_cents,
    ).order_by(AccountValuation.valuation_date)
    result: dict[int, list[tuple[date, int]]] = defaultdict(list)
    for account_id, day, value in session.execute(query):
        result[account_id].append((day, value))
    return result


def trades_by_account(session: Session) -> dict[int, list[tuple[date, int]]]:
    """Net amount paid for shares per day (buying is a negative amount), per account."""
    query = (
        select(
            Transaction.account_id, Transaction.booking_date, -func.sum(Transaction.amount_cents)
        )
        .where(Transaction.transaction_type.in_(TRADE_TYPES))
        .group_by(Transaction.account_id, Transaction.booking_date)
        .order_by(Transaction.booking_date)
    )
    result: dict[int, list[tuple[date, int]]] = defaultdict(list)
    for account_id, day, amount in session.execute(query):
        result[account_id].append((day, amount))
    return result
