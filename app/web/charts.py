"""Turn dashboard data into the JSON that static/charts.js draws. Amounts stay in cents."""

from datetime import date
from typing import Any
from urllib.parse import urlencode

from app.services.dashboard_service import MonthTotals
from app.services.period import Period, end_of_month
from app.services.wealth_service import AccountLine, WealthSeries, sum_known
from app.web.templating import format_month

# The chart palette has seven account colours; more accounts fold into one line.
MAX_ACCOUNT_LINES = 7
OTHER_ACCOUNTS = "Overige rekeningen"


def transactions_query(start: date, end: date) -> str:
    """Query string for the transaction list of a period, without internal transfers."""
    return urlencode({"van": start.isoformat(), "tot": end.isoformat(), "zonder_overboekingen": 1})


def monthly_chart(months: list[MonthTotals], period: Period) -> dict[str, Any]:
    """Income, expenses and net result per month, plus a link per month."""
    return {
        "labels": [format_month(item.month) for item in months],
        "income": [item.income_cents for item in months],
        "expenses": [item.expense_cents for item in months],
        "net": [item.net_cents for item in months],
        "links": [month_link(item.month, period) for item in months],
    }


def month_link(month: date, period: Period) -> str:
    """Transaction list of the part of the month that lies inside the period."""
    start = max(month, period.start)
    end = min(end_of_month(month), period.end)
    return f"/transacties?{transactions_query(start, end)}"


def wealth_chart(series: WealthSeries) -> dict[str, Any]:
    """Month-end balance per account and in total."""
    lines = fold_small_accounts(series.lines, len(series.months))
    return {
        "labels": [format_month(month) for month in series.months],
        "lines": lines,
        "total": series.totals,
    }


def fold_small_accounts(lines: list[AccountLine], month_count: int) -> list[dict[str, Any]]:
    """One line per account; beyond the palette, the smallest accounts are added together."""
    if len(lines) <= MAX_ACCOUNT_LINES:
        return [chart_line(line.account.display_name, line.balances) for line in lines]
    largest_first = sorted(lines, key=latest_size, reverse=True)
    kept = largest_first[: MAX_ACCOUNT_LINES - 1]
    folded = largest_first[MAX_ACCOUNT_LINES - 1 :]
    shown = [chart_line(line.account.display_name, line.balances) for line in lines if line in kept]
    other = [sum_known(line.balances[index] for line in folded) for index in range(month_count)]
    return [*shown, chart_line(OTHER_ACCOUNTS, other)]


def chart_line(name: str, values: list[int | None]) -> dict[str, Any]:
    """One line of the wealth chart."""
    return {"name": name, "values": values}


def latest_size(line: AccountLine) -> int:
    """Size of the last known balance, used to decide which accounts to fold."""
    known = [balance for balance in line.balances if balance is not None]
    return abs(known[-1]) if known else 0
