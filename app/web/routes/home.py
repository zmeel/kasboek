"""Overview page (dashboard) for a chosen period."""

from datetime import date
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.services.account_service import ACCOUNT_TYPES
from app.services.dashboard_service import Dashboard, build_dashboard, has_transactions
from app.services.period import PERIOD_NAMES, PeriodChoice, choose_period
from app.web.charts import monthly_chart, transactions_query, wealth_chart
from app.web.dependencies import DbSession
from app.web.templating import templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request, session: DbSession, periode: str = "", van: str = "", tot: str = ""
) -> HTMLResponse:
    """Key figures, charts and top lists of the chosen period."""
    if not has_transactions(session):
        return templates.TemplateResponse(request, "home.html", {"dashboard": None})
    today = date.today()
    period, error = choose_period(periode, van, tot, today)
    context = dashboard_context(build_dashboard(session, period, today))
    context["error"] = error
    return templates.TemplateResponse(request, "home.html", context)


def dashboard_context(data: Dashboard) -> dict[str, Any]:
    """Template values: the data, chart JSON and links to the transaction list."""
    period = data.period
    return {
        "dashboard": data,
        "period_names": PERIOD_NAMES,
        "custom_choice": PeriodChoice.CUSTOM,
        "period_query": transactions_query(period.start, period.end),
        "monthly_chart": monthly_chart(data.months, period),
        "wealth_chart": wealth_chart(data.wealth_series),
        "account_types": ACCOUNT_TYPES,
    }
