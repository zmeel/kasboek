"""Value page of an imported investment account: valuations from a portfolio export or by hand."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db.models import Account
from app.services.account_service import account_overviews
from app.services.valuation_service import (
    ValuationError,
    delete_valuation,
    investment_account,
    save_portfolio_valuation,
    save_total_valuation,
    valuation_overviews,
)
from app.web.dependencies import DbSession
from app.web.routes.imports import read_upload, settings
from app.web.templating import templates

router = APIRouter(prefix="/rekeningen")

HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_SEE_OTHER = 303
NOTICES = {
    "opgeslagen": "De waardering is opgeslagen.",
    "verwijderd": "De waardering is verwijderd.",
}


@router.get("/{account_id}/waarde", response_class=HTMLResponse)
def valuation_page(
    request: Request, session: DbSession, account_id: int, melding: str = ""
) -> HTMLResponse:
    """Current value, the two valuation forms and earlier valuations."""
    return render_page(request, session, account_id, notice=NOTICES.get(melding))


@router.post("/{account_id}/waarde/portefeuille", response_model=None)
def add_portfolio_valuation(
    request: Request,
    session: DbSession,
    account_id: int,
    valuation_date: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
) -> Response:
    """Store the value of the positions from a DEGIRO portfolio export."""
    try:
        content = read_upload(file, settings(request).max_upload_bytes)
        save_portfolio_valuation(session, account_id, valuation_date, content)
    except ValueError as error:
        session.rollback()
        return render_page(request, session, account_id, error=str(error))
    return redirect_to_page(account_id, "opgeslagen")


@router.post("/{account_id}/waarde/totaal", response_model=None)
def add_total_valuation(
    request: Request,
    session: DbSession,
    account_id: int,
    valuation_date: Annotated[str, Form()],
    total: Annotated[str, Form()],
) -> Response:
    """Store the total value of the account entered by hand."""
    try:
        save_total_valuation(session, account_id, valuation_date, total)
    except ValuationError as error:
        session.rollback()
        return render_page(request, session, account_id, error=str(error))
    return redirect_to_page(account_id, "opgeslagen")


@router.post("/{account_id}/waarde/{valuation_id}/verwijderen")
def remove_valuation(session: DbSession, account_id: int, valuation_id: int) -> RedirectResponse:
    """Remove one valuation."""
    delete_valuation(session, account_id, valuation_id)
    return redirect_to_page(account_id, "verwijderd")


def redirect_to_page(account_id: int, notice: str) -> RedirectResponse:
    """Back to the value page with a message."""
    return RedirectResponse(f"/rekeningen/{account_id}/waarde?melding={notice}", HTTP_SEE_OTHER)


def render_page(
    request: Request,
    session: Session,
    account_id: int,
    *,
    notice: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """The value page."""
    account = account_or_404(session, account_id)
    context = {
        "account": account,
        "overview": next(item for item in account_overviews(session) if item.account == account),
        "valuations": valuation_overviews(session, account_id),
        "today": date.today().isoformat(),
        "notice": notice,
        "error": error,
    }
    status = HTTP_BAD_REQUEST if error else 200
    return templates.TemplateResponse(request, "valuations.html", context, status_code=status)


def account_or_404(session: Session, account_id: int) -> Account:
    """The imported investment account, or a 404 page for any other account."""
    try:
        return investment_account(session, account_id)
    except ValuationError as error:
        raise HTTPException(status_code=HTTP_NOT_FOUND, detail=str(error)) from error
