"""Page of one account without import: its bookings, and interest entered by hand."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db.models import Account
from app.services.account_service import AccountError
from app.services.manual_account_service import (
    BookingInput,
    account_bookings,
    account_summary,
    add_manual_booking,
    delete_manual_booking,
    manual_account,
)
from app.web.dependencies import DbSession
from app.web.templating import templates

router = APIRouter(prefix="/rekeningen")

HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_SEE_OTHER = 303
NOTICES = {
    "geboekt": "De boeking is toegevoegd.",
    "verwijderd": "De boeking is verwijderd.",
}


def booking_form(
    booking_date: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
) -> BookingInput:
    """Read the add-booking form."""
    return BookingInput(booking_date, amount, description or None)


@router.get("/{account_id}", response_class=HTMLResponse)
def manual_account_page(
    request: Request, session: DbSession, account_id: int, melding: str = ""
) -> HTMLResponse:
    """Summary, the add-booking form and all bookings of a manual account."""
    return render_page(request, session, account_id, None, notice=NOTICES.get(melding))


@router.post("/{account_id}/boekingen", response_model=None)
def add_booking(
    request: Request,
    session: DbSession,
    account_id: int,
    data: Annotated[BookingInput, Depends(booking_form)],
) -> Response:
    """Book interest (or another amount) on the account."""
    try:
        add_manual_booking(session, account_id, data)
    except AccountError as error:
        session.rollback()
        return render_page(request, session, account_id, data, error=str(error))
    return redirect_to_account(account_id, "geboekt")


@router.post("/{account_id}/boekingen/{transaction_id}/verwijderen", response_model=None)
def remove_booking(
    request: Request, session: DbSession, account_id: int, transaction_id: int
) -> Response:
    """Remove a booking that was entered by hand."""
    try:
        delete_manual_booking(session, account_id, transaction_id)
    except AccountError as error:
        return render_page(request, session, account_id, None, error=str(error))
    return redirect_to_account(account_id, "verwijderd")


def redirect_to_account(account_id: int, notice: str) -> RedirectResponse:
    """Back to the account page with a message."""
    url = f"/rekeningen/{account_id}?melding={notice}"
    return RedirectResponse(url, status_code=HTTP_SEE_OTHER)


def render_page(
    request: Request,
    session: Session,
    account_id: int,
    form: BookingInput | None,
    *,
    notice: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """The account page."""
    context = {
        "account": account_or_404(session, account_id),
        "summary": account_summary(session, account_id),
        "bookings": account_bookings(session, account_id),
        "form": form or empty_form(),
        "notice": notice,
        "error": error,
    }
    status = HTTP_BAD_REQUEST if error else 200
    return templates.TemplateResponse(request, "manual_account.html", context, status_code=status)


def account_or_404(session: Session, account_id: int) -> Account:
    """The manual account, or a 404 page for unknown and imported accounts."""
    try:
        return manual_account(session, account_id)
    except AccountError as error:
        raise HTTPException(status_code=HTTP_NOT_FOUND, detail=str(error)) from error


def empty_form() -> BookingInput:
    """The add-booking form for today."""
    return BookingInput(date.today().isoformat(), "", None)
