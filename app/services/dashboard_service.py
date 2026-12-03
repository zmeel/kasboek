"""Financial overview for a period: key figures, months, top lists and accounts.

Internal transfers (money between own accounts) never count as income or expenses.
Expenses are returned as positive numbers; the net result is income minus expenses.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.orm import Session

from app.db.models import ImportBatch, Label, Transaction, TransactionLabel
from app.db.queries import TransactionFilter, filter_conditions
from app.services.account_service import AccountOverview, account_overviews
from app.services.period import Period
from app.services.search_service import calculate_totals
from app.services.wealth_service import Wealth, WealthSeries, month_end_balances, wealth_on

TOP_LIST_SIZE = 10
PERCENT = Decimal(100)
ONE_DECIMAL = Decimal("0.1")


@dataclass(frozen=True)
class Summary:
    """Income and expenses (both positive) of a period."""

    income_cents: int
    expense_cents: int

    @property
    def net_cents(self) -> int:
        """Income minus expenses."""
        return self.income_cents - self.expense_cents

    @property
    def savings_rate(self) -> Decimal | None:
        """Net result as a percentage of income; None without income."""
        if self.income_cents <= 0:
            return None
        rate = Decimal(self.net_cents) / Decimal(self.income_cents) * PERCENT
        return rate.quantize(ONE_DECIMAL, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class MonthTotals:
    """Income and expenses (both positive) of one month."""

    month: date
    income_cents: int
    expense_cents: int

    @property
    def net_cents(self) -> int:
        """Income minus expenses."""
        return self.income_cents - self.expense_cents


@dataclass(frozen=True)
class LabelTotal:
    """Net expenses of one label in the period (refunds lower them)."""

    label: Label
    expense_cents: int
    count: int


@dataclass(frozen=True)
class CounterpartyTotal:
    """Net expenses paid to one counterparty in the period."""

    name: str
    expense_cents: int
    count: int


@dataclass(frozen=True)
class AccountRow:
    """An account with its latest balance and the moment it was last imported."""

    overview: AccountOverview
    last_import: datetime | None


@dataclass(frozen=True)
class Dashboard:
    """Everything the overview page shows for one period."""

    period: Period
    current: Summary
    previous: Summary
    wealth: Wealth
    previous_wealth: Wealth
    months: list[MonthTotals]
    wealth_series: WealthSeries
    top_labels: list[LabelTotal]
    label_overlap: int
    top_counterparties: list[CounterpartyTotal]
    unlabeled_count: int
    accounts: list[AccountRow]


def build_dashboard(session: Session, period: Period, today: date) -> Dashboard:
    """Collect the overview of the period."""
    previous = period.previous()
    top_labels = top_expense_labels(session, period)
    return Dashboard(
        period=period,
        current=period_summary(session, period),
        previous=period_summary(session, previous),
        wealth=wealth_on(session, min(period.end, today)),
        previous_wealth=wealth_on(session, previous.end),
        months=monthly_totals(session, period),
        wealth_series=month_end_balances(session, period.months, period.end),
        top_labels=top_labels,
        label_overlap=overlap_count(session, period, [item.label.id for item in top_labels]),
        top_counterparties=top_counterparties(session, period),
        unlabeled_count=unlabeled_count(session, period),
        accounts=account_rows(session),
    )


def has_transactions(session: Session) -> bool:
    """True once anything has been imported."""
    return session.scalar(select(Transaction.id).limit(1)) is not None


def period_filter(period: Period, **options: Any) -> TransactionFilter:
    """Search for the transactions in the period, without internal transfers."""
    return TransactionFilter(
        date_from=period.start, date_to=period.end, include_transfers=False, **options
    )


def period_summary(session: Session, period: Period) -> Summary:
    """Income and expenses of the period."""
    totals = calculate_totals(session, period_filter(period))
    return Summary(totals.income_cents, -totals.expense_cents)


def monthly_totals(session: Session, period: Period) -> list[MonthTotals]:
    """Income and expenses per month; months without transactions are zero."""
    month = func.strftime("%Y-%m-01", Transaction.booking_date)
    amount = Transaction.amount_cents
    query = (
        select(month, sum_where(amount > 0), sum_where(amount < 0))
        .where(*filter_conditions(period_filter(period)))
        .group_by(month)
    )
    found = {
        date.fromisoformat(key): (income, expenses)
        for key, income, expenses in session.execute(query)
    }
    return [month_totals(start, found.get(start, (0, 0))) for start in period.months]


def month_totals(month: date, sums: tuple[int, int]) -> MonthTotals:
    """Totals of one month from the SQL sums (expenses there are negative)."""
    income, expenses = sums
    return MonthTotals(month, income, -expenses)


def sum_where(condition: ColumnElement[bool]) -> ColumnElement[int]:
    """SUM of the amounts that meet the condition (0 when there are none)."""
    return func.coalesce(func.sum(case((condition, Transaction.amount_cents), else_=0)), 0)


def top_expense_labels(session: Session, period: Period) -> list[LabelTotal]:
    """Labels with the highest net expenses in the period."""
    total = func.sum(Transaction.amount_cents)
    query = (
        select(Label, total, func.count(Transaction.id))
        .join(TransactionLabel, TransactionLabel.label_id == Label.id)
        .join(Transaction, Transaction.id == TransactionLabel.transaction_id)
        .where(*filter_conditions(period_filter(period)))
        .group_by(Label.id)
        .having(total < 0)
        .order_by(total, Label.name)
        .limit(TOP_LIST_SIZE)
    )
    return [LabelTotal(label, -cents, count) for label, cents, count in session.execute(query)]


def overlap_count(session: Session, period: Period, label_ids: list[int]) -> int:
    """How many transactions in the period have more than one of these labels."""
    multi_labelled = (
        select(TransactionLabel.transaction_id)
        .where(TransactionLabel.label_id.in_(label_ids))
        .group_by(TransactionLabel.transaction_id)
        .having(func.count() > 1)
    )
    query = select(func.count(Transaction.id)).where(
        Transaction.id.in_(multi_labelled), *filter_conditions(period_filter(period))
    )
    return session.scalar(query) or 0


def top_counterparties(session: Session, period: Period) -> list[CounterpartyTotal]:
    """Counterparties that received the most money (net) in the period."""
    total = func.sum(Transaction.amount_cents)
    query = (
        select(Transaction.counterparty_name, total, func.count(Transaction.id))
        .where(
            Transaction.counterparty_name.is_not(None), *filter_conditions(period_filter(period))
        )
        .group_by(Transaction.counterparty_name)
        .having(total < 0)
        .order_by(total, Transaction.counterparty_name)
        .limit(TOP_LIST_SIZE)
    )
    return [
        CounterpartyTotal(name or "", -cents, count)
        for name, cents, count in session.execute(query)
    ]


def unlabeled_count(session: Session, period: Period) -> int:
    """Transactions in the period (excluding internal transfers) without any label."""
    return calculate_totals(session, period_filter(period, unlabeled=True)).count


def account_rows(session: Session) -> list[AccountRow]:
    """All accounts with balance and the date of their most recent import."""
    imports = last_import_dates(session)
    return [AccountRow(item, imports.get(item.account.id)) for item in account_overviews(session)]


def last_import_dates(session: Session) -> dict[int, datetime]:
    """Per account: when the newest import with transactions of it took place."""
    query = (
        select(Transaction.account_id, func.max(ImportBatch.imported_at))
        .join(ImportBatch, ImportBatch.id == Transaction.import_batch_id)
        .group_by(Transaction.account_id)
    )
    return {account_id: imported_at for account_id, imported_at in session.execute(query)}
