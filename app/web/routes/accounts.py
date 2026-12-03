"""Accounts page: overview, own accounts added by hand, and suggestions."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.services.account_service import (
    ACCOUNT_TYPES,
    AccountError,
    AccountInput,
    account_overviews,
    add_own_account,
    delete_manual_account,
    suggest_own_accounts,
    update_account,
)
from app.web.dependencies import DbSession
from app.web.templating import templates

router = APIRouter(prefix="/rekeningen")

HTTP_BAD_REQUEST = 400
HTTP_SEE_OTHER = 303


def account_form(
    account_number: Annotated[str, Form()],
    account_type: Annotated[str, Form()],
    name: Annotated[str, Form()] = "",
) -> AccountInput:
    """Read the add-account form."""
    return AccountInput(account_number, name or None, account_type)


@router.get("", response_class=HTMLResponse)
def account_page(
    request: Request,
    session: DbSession,
    zoek: str = "",
    toegevoegd: str = "",
    intern: int = 0,
    melding: str = "",
) -> HTMLResponse:
    """Accounts, the add form and suggested own accounts."""
    notice = added_notice(toegevoegd, intern) or saved_notice(melding)
    return render_page(request, session, search=zoek, notice=notice)


@router.post("", response_model=None)
def add_account(
    request: Request, session: DbSession, data: Annotated[AccountInput, Depends(account_form)]
) -> Response:
    """Register an own account (from the form or a suggestion)."""
    try:
        account, newly_internal = add_own_account(session, data)
    except AccountError as error:
        session.rollback()
        return render_page(request, session, error=str(error))
    query = f"toegevoegd={account.account_number}&intern={newly_internal}"
    return RedirectResponse(f"/rekeningen?{query}", status_code=HTTP_SEE_OTHER)


@router.post("/{account_id}", response_model=None)
def save_account(
    request: Request,
    session: DbSession,
    account_id: int,
    account_type: Annotated[str, Form()],
    name: Annotated[str, Form()] = "",
    alias_number: Annotated[str, Form()] = "",
) -> Response:
    """Change the name, type and extra number of an account."""
    try:
        update_account(session, account_id, name, account_type, alias_number)
    except AccountError as error:
        session.rollback()
        return render_page(request, session, error=str(error))
    return RedirectResponse("/rekeningen?melding=opgeslagen", status_code=HTTP_SEE_OTHER)


@router.post("/{account_id}/verwijderen", response_model=None)
def remove_account(request: Request, session: DbSession, account_id: int) -> Response:
    """Remove an account that was added by hand."""
    try:
        delete_manual_account(session, account_id)
    except AccountError as error:
        return render_page(request, session, error=str(error))
    return RedirectResponse("/rekeningen?melding=verwijderd", status_code=HTTP_SEE_OTHER)


def render_page(
    request: Request,
    session: Session,
    *,
    search: str = "",
    notice: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """The accounts page."""
    context = {
        "accounts": account_overviews(session),
        "suggestions": suggest_own_accounts(session, search or None),
        "account_types": ACCOUNT_TYPES,
        "search": search,
        "notice": notice,
        "error": error,
    }
    status_code = HTTP_BAD_REQUEST if error else 200
    return templates.TemplateResponse(request, "accounts.html", context, status_code=status_code)


def added_notice(account_number: str, newly_internal: int) -> str | None:
    """Message after adding an own account."""
    if not account_number:
        return None
    transfers = "transactie is" if newly_internal == 1 else "transacties zijn"
    return (
        f"Rekening {account_number} is toegevoegd als eigen rekening. "
        f"{newly_internal} {transfers} nu een interne overboeking."
    )


def saved_notice(message: str) -> str | None:
    """Message after saving or removing an account."""
    messages = {
        "opgeslagen": "De rekening is opgeslagen.",
        "verwijderd": "De rekening is verwijderd; overboekingen ernaartoe tellen weer mee.",
    }
    return messages.get(message)
