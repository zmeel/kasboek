"""Statistics page: one view (tab) at a time over the chosen filter, period and measure."""

from collections.abc import Callable
from datetime import date
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.services.dashboard_service import has_transactions
from app.services.label_service import label_overviews
from app.services.period import PERIOD_NAMES, PeriodChoice, shift_months
from app.services.search_service import list_accounts
from app.services.statistics.common import MEASURE_NAMES, all_dates
from app.services.statistics.counterparties import per_counterparty, recurring_payments
from app.services.statistics.labels import label_distribution, labels_per_month
from app.services.statistics.patterns import amount_histogram, per_weekday
from app.services.statistics.trends import MAX_YEARS, monthly_trend, year_comparison
from app.web.dependencies import DbSession
from app.web.statistics_charts import (
    bin_label,
    distribution_chart,
    histogram_chart,
    label_colors,
    label_link,
    labels_month_chart,
    sublabels_link,
    trend_chart,
    weekday_chart,
    year_chart,
)
from app.web.statistics_params import VIEW_NAMES, Selection, View, read_selection
from app.web.templating import templates

router = APIRouter(prefix="/statistieken")

# Fields the filter form shows itself; other filter parameters travel along hidden.
FORM_KEYS = {"q", "label", "rekening"}
HIDDEN_FILTER_NAMES = {
    "niet_label": "zonder label",
    "zonder_label": "alleen zonder label",
    "tag": "tag",
    "tagmodus": "tagmodus",
    "niet_tag": "zonder tag",
    "richting": "richting",
    "min": "bedrag vanaf",
    "max": "bedrag tot en met",
    "soort": "mutatiesoort",
    "tegenpartij": "tegenpartij",
    "weekdag": "weekdag",
}


@router.get("", response_class=HTMLResponse)
def statistics_page(request: Request, session: DbSession) -> HTMLResponse:
    """The chosen statistics view."""
    if not has_transactions(session):
        return templates.TemplateResponse(request, "statistics.html", {"selection": None})
    selection = read_selection(request.query_params, date.today())
    context = page_context(session, selection) | VIEWS[selection.view](session, selection)
    return templates.TemplateResponse(request, "statistics.html", context)


def page_context(session: Session, selection: Selection) -> dict[str, Any]:
    """Values every view needs: tabs, filter choices and the selection."""
    return {
        "selection": selection,
        "views": [(view, VIEW_NAMES[view], selection.page_link(view)) for view in View],
        "period_names": PERIOD_NAMES,
        "custom_choice": PeriodChoice.CUSTOM,
        "measure_names": MEASURE_NAMES,
        "labels": label_overviews(session),
        "accounts": list_accounts(session),
        "hidden_filters": hidden_filters(selection),
        "hidden_filter_names": hidden_filter_names(selection),
        "label_link": label_link,
        "sublabels_link": sublabels_link,
    }


def hidden_filters(selection: Selection) -> list[tuple[str, str]]:
    """Filter parameters that the form does not show (they came from the transaction list)."""
    return [pair for pair in selection.filter_pairs if pair[0] not in FORM_KEYS]


def hidden_filter_names(selection: Selection) -> list[str]:
    """Readable names of those parameters."""
    keys = dict.fromkeys(key for key, _ in hidden_filters(selection))
    return [HIDDEN_FILTER_NAMES.get(key, key) for key in keys]


def labels_view(session: Session, selection: Selection) -> dict[str, Any]:
    """Labels x months."""
    months = selection.period.months
    data = labels_per_month(session, selection.search, selection.measure, months)
    totals = monthly_trend(session, selection.search, selection.measure, months).values
    return {
        "data": data,
        "chart": labels_month_chart(data, selection),
        "colors": label_colors(data.rows),
        "month_totals": totals,
    }


def distribution_view(session: Session, selection: Selection) -> dict[str, Any]:
    """Share of every label."""
    data = label_distribution(session, selection.search, selection.measure)
    return {"data": data, "chart": distribution_chart(data, selection)}


def trend_view(session: Session, selection: Selection) -> dict[str, Any]:
    """Monthly amounts with a moving average."""
    data = monthly_trend(session, selection.search, selection.measure, selection.period.months)
    return {"data": data, "chart": trend_chart(data, selection)}


def years_view(session: Session, selection: Selection) -> dict[str, Any]:
    """The same months in different years; ignores the period."""
    data = year_comparison(session, all_dates(selection.search), selection.measure)
    return {"data": data, "chart": year_chart(data, selection), "max_years": MAX_YEARS}


def counterparties_view(session: Session, selection: Selection) -> dict[str, Any]:
    """Totals per counterparty."""
    return {"data": per_counterparty(session, selection.search, selection.measure)}


def recurring_view(session: Session, selection: Selection) -> dict[str, Any]:
    """Counterparties with a similar amount in several months."""
    last_month = selection.period.end.replace(day=1)
    return {
        "data": recurring_payments(session, selection.search, selection.measure),
        "active_since": shift_months(last_month, -1),
    }


def patterns_view(session: Session, selection: Selection) -> dict[str, Any]:
    """Per weekday and per amount range."""
    days = per_weekday(session, selection.search, selection.measure)
    bins = amount_histogram(session, selection.search, selection.measure)
    return {
        "days": days,
        "bins": bins,
        "bin_labels": [bin_label(item) for item in bins],
        "weekday_chart": weekday_chart(days, selection),
        "histogram_chart": histogram_chart(bins, selection),
    }


VIEWS: dict[View, Callable[[Session, Selection], dict[str, Any]]] = {
    View.LABELS: labels_view,
    View.DISTRIBUTION: distribution_view,
    View.TREND: trend_view,
    View.YEARS: years_view,
    View.COUNTERPARTIES: counterparties_view,
    View.RECURRING: recurring_view,
    View.PATTERNS: patterns_view,
}
