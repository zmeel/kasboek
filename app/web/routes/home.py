"""Start page. Becomes the dashboard in phase 4."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select

from app.db.models import Account, Transaction
from app.web.dependencies import DbSession
from app.web.templating import templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def home(request: Request, session: DbSession) -> HTMLResponse:
    """Show how many accounts and transactions the database holds."""
    context = {
        "account_count": count_rows(session, Account),
        "transaction_count": count_rows(session, Transaction),
    }
    return templates.TemplateResponse(request, "home.html", context)


def count_rows(session: DbSession, model: type[Account] | type[Transaction]) -> int:
    """Number of rows in the table of the given model."""
    return session.scalar(select(func.count()).select_from(model)) or 0
