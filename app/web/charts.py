"""Chart data for static/charts.js, and the overview's charts.

A chart is a dict with x-axis labels, datasets and optionally links (one per x-value, or
one list per dataset). Colours are names of CSS tokens ("series-1", "text", ...), so the
browser picks the light or dark value. Amounts stay in cents.
"""

from datetime import date
from typing import Any, Literal
from urllib.parse import urlencode

from app.services.dashboard_service import MonthTotals
from app.services.period import Period, end_of_month
from app.services.wealth_service import AccountLine, WealthSeries, sum_known
from app.web.templating import format_month

# The chart palette has seven colours; more series fold into one "other" series.
PALETTE_SIZE = 7
MAX_ACCOUNT_LINES = PALETTE_SIZE
OTHER_ACCOUNTS = "Overige rekeningen"
OTHER_COLOR = "series-other"
NEUTRAL_COLOR = "series-none"
TEXT_COLOR = "text"

Links = list[str] | list[list[str]]
Unit = Literal["euro", "count"]


def chart(
    labels: list[str],
    datasets: list[dict[str, Any]],
    *,
    links: Links | None = None,
    unit: Unit = "euro",
    layout: Literal["grouped", "stacked", "horizontal", "histogram"] = "grouped",
) -> dict[str, Any]:
    """One chart for charts.js."""
    return {"labels": labels, "datasets": datasets, "links": links, "unit": unit, "layout": layout}


def bars(name: str, values: list[int], color: str) -> dict[str, Any]:
    """A bar dataset."""
    return {"kind": "bar", "name": name, "values": values, "color": color}


def line(name: str, values: list[int | None], color: str, *, points: bool = True) -> dict[str, Any]:
    """A line dataset; without points for long, smooth series."""
    return {"kind": "line", "name": name, "values": values, "color": color, "points": points}


def series_color(position: int) -> str:
    """Colour token of the n-th series (0-based) in the fixed palette order."""
    return f"series-{position % PALETTE_SIZE + 1}"


def transactions_query(start: date, end: date) -> str:
    """Query string for the transaction list of a period, without internal transfers."""
    return urlencode({"van": start.isoformat(), "tot": end.isoformat(), "zonder_overboekingen": 1})


def monthly_chart(months: list[MonthTotals], period: Period) -> dict[str, Any]:
    """Income and expenses per month as bars, the net result as a line."""
    datasets = [
        bars("Inkomsten", [item.income_cents for item in months], series_color(0)),
        bars("Uitgaven", [item.expense_cents for item in months], series_color(1)),
        line("Netto", [item.net_cents for item in months], TEXT_COLOR),
    ]
    links = [month_link(item.month, period) for item in months]
    return chart([format_month(item.month) for item in months], datasets, links=links)


def month_link(month: date, period: Period) -> str:
    """Transaction list of the part of the month that lies inside the period."""
    start = max(month, period.start)
    end = min(end_of_month(month), period.end)
    return f"/transacties?{transactions_query(start, end)}"


def wealth_chart(series: WealthSeries) -> dict[str, Any]:
    """Month-end balance in total and per account."""
    total = line("Totaal", series.totals, TEXT_COLOR, points=False)
    accounts = [
        line(name, values, series_color(position), points=False)
        for position, (name, values) in enumerate(
            fold_small_accounts(series.lines, len(series.months))
        )
    ]
    return chart([format_month(month) for month in series.months], [total, *accounts])


def fold_small_accounts(
    lines: list[AccountLine], month_count: int
) -> list[tuple[str, list[int | None]]]:
    """(name, balances) per account; beyond the palette the smallest are added together."""
    if len(lines) <= MAX_ACCOUNT_LINES:
        return [(item.account.display_name, item.balances) for item in lines]
    largest_first = sorted(lines, key=latest_size, reverse=True)
    kept = largest_first[: MAX_ACCOUNT_LINES - 1]
    folded = largest_first[MAX_ACCOUNT_LINES - 1 :]
    shown = [(item.account.display_name, item.balances) for item in lines if item in kept]
    other = [sum_known(item.balances[index] for item in folded) for index in range(month_count)]
    return [*shown, (OTHER_ACCOUNTS, other)]


def latest_size(account_line: AccountLine) -> int:
    """Size of the last known balance, used to decide which accounts to fold."""
    known = [balance for balance in account_line.balances if balance is not None]
    return abs(known[-1]) if known else 0
