"""Transaction list with filters, and the transaction detail page with its labels."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db.models import Label, Transaction
from app.services.counterparty_account_service import (
    AccountQuery,
    AccountSort,
    counterparty_accounts,
)
from app.services.export_service import export_csv
from app.services.label_service import (
    LabelError,
    add_label_to_transaction,
    get_or_create_label,
    label_overviews,
    remove_label_from_transaction,
)
from app.services.search_service import (
    SortOrder,
    get_transaction,
    list_accounts,
    list_transaction_types,
    raw_fields,
    search_transactions,
)
from app.services.transfer_service import set_internal_transfer
from app.web.dependencies import DbSession
from app.web.filter_params import PAGE, SORT, filter_from_params, filter_query, int_value
from app.web.templating import templates

router = APIRouter(prefix="/transacties")

HTTP_NOT_FOUND = 404
SUGGESTED_ACCOUNTS = 500  # suggestions in the filter field; the full list has its own page
HTTP_SEE_OTHER = 303
BULK_MESSAGES = {
    "toegevoegd": "{labels} toegevoegd aan {count} transacties.",
    "verwijderd": "{labels} verwijderd van {count} transacties.",
}
FOLLOW_UP_NOTICE = (
    "Je ziet nu dezelfde transacties (met wat je net hebt toegevoegd) in plaats van het "
    "filter 'zonder label', zodat je er meteen nog een label bij kunt zetten."
)
BULK_ERRORS = {
    "geen_label": "Vul een label in.",
    "onbekend_label": "Dat label bestaat niet, dus er valt niets te verwijderen.",
    "geen_selectie": "Je hebt geen transacties aangevinkt.",
    "ongeldig_label": "Die labelnaam kan niet worden gebruikt.",
    "ongeldige_actie": "Onbekende actie.",
}


@router.get("", response_class=HTMLResponse)
def transaction_list(request: Request, session: DbSession) -> HTMLResponse:
    """Filters, totals, one page of results and the bulk label form."""
    params = request.query_params
    parsed = filter_from_params(params)
    order = sort_order(params.get(SORT))
    page = search_transactions(session, parsed.search, int_value(params, PAGE, 1), order)
    context = {
        **filter_choices(session),
        "page": page,
        "params": params,
        "order": order,
        "filter_query": filter_query(params),
        "errors": parsed.errors,
        "notice": bulk_notice(session, params),
        "bulk_error": BULK_ERRORS.get(params.get("fout") or ""),
    }
    return templates.TemplateResponse(request, "transactions.html", context)


# Declared before "/{transaction_id}", which would otherwise catch "export".
@router.get("/export")
def export_transactions(request: Request, session: DbSession) -> Response:
    """All matching transactions (not only this page) as a CSV download."""
    search = filter_from_params(request.query_params).search
    filename = f"kasboek-transacties-{date.today().isoformat()}.csv"
    return Response(
        export_csv(session, search),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/tegenrekeningen", response_class=HTMLResponse)
def counterparty_account_list(
    request: Request,
    session: DbSession,
    zoek: str = "",
    sorteer: str = "",
    zonder_label: str = "",
) -> HTMLResponse:
    """Every counterparty account number; each links to its transactions."""
    query = AccountQuery(zoek or None, account_sort(sorteer), unlabeled_only=bool(zonder_label))
    context = {
        "items": counterparty_accounts(session, query),
        "query": query,
        "sort_orders": list(AccountSort),
    }
    return templates.TemplateResponse(request, "counterparty_accounts.html", context)


@router.get("/{transaction_id}", response_class=HTMLResponse)
def transaction_detail(request: Request, session: DbSession, transaction_id: int) -> HTMLResponse:
    """All fields of one transaction, its labels and the original CSV row."""
    transaction = require_transaction(session, transaction_id)
    context = {
        "transaction": transaction,
        "raw": raw_fields(transaction),
        "labels": label_overviews(session),
    }
    return templates.TemplateResponse(request, "transaction_detail.html", context)


@router.post("/{transaction_id}/labels", response_model=None)
def add_label(
    request: Request, session: DbSession, transaction_id: int, label_name: Annotated[str, Form()]
) -> Response:
    """Attach an existing or new label (HTMX: returns the updated label block)."""
    require_transaction(session, transaction_id)
    error = None
    try:
        label = get_or_create_label(session, label_name)
        add_label_to_transaction(session, transaction_id, label.id)
    except LabelError as label_error:
        error = str(label_error)
    return label_block(request, session, transaction_id, error)


@router.post("/{transaction_id}/labels/{label_id}/verwijderen", response_model=None)
def remove_label(
    request: Request, session: DbSession, transaction_id: int, label_id: int
) -> Response:
    """Detach a label (HTMX: returns the updated label block)."""
    remove_label_from_transaction(session, transaction_id, label_id)
    return label_block(request, session, transaction_id, error=None)


@router.post("/{transaction_id}/overboeking")
def toggle_transfer(
    session: DbSession, transaction_id: int, is_internal: Annotated[bool, Form()]
) -> RedirectResponse:
    """Mark or unmark the transaction as an internal transfer, by hand."""
    require_transaction(session, transaction_id)
    set_internal_transfer(session, transaction_id, is_internal)
    return RedirectResponse(f"/transacties/{transaction_id}", status_code=HTTP_SEE_OTHER)


def label_block(
    request: Request, session: Session, transaction_id: int, error: str | None
) -> Response:
    """The label block for HTMX requests; a redirect to the detail page otherwise."""
    if "HX-Request" not in request.headers:
        return RedirectResponse(f"/transacties/{transaction_id}", status_code=HTTP_SEE_OTHER)
    session.expire_all()
    context = {
        "transaction": require_transaction(session, transaction_id),
        "labels": label_overviews(session),
        "label_error": error,
    }
    return templates.TemplateResponse(request, "_transaction_labels.html", context)


def require_transaction(session: Session, transaction_id: int) -> Transaction:
    """The transaction, or a 404 page."""
    transaction = get_transaction(session, transaction_id)
    if transaction is None:
        raise HTTPException(status_code=HTTP_NOT_FOUND, detail="Transactie niet gevonden")
    return transaction


def filter_choices(session: Session) -> dict[str, Any]:
    """Options for the filter form."""
    return {
        "accounts": list_accounts(session),
        "labels": label_overviews(session),
        "transaction_types": list_transaction_types(session),
        "sort_orders": list(SortOrder),
        "counterparty_accounts": counterparty_accounts(
            session, AccountQuery(limit=SUGGESTED_ACCOUNTS)
        ),
    }


def account_sort(value: str) -> AccountSort:
    """The requested order of the counterparty accounts, most transactions first by default."""
    try:
        return AccountSort(value or AccountSort.COUNT)
    except ValueError:
        return AccountSort.COUNT


def sort_order(value: str | None) -> SortOrder:
    """The requested sort order, newest first by default."""
    try:
        return SortOrder(value or SortOrder.NEWEST)
    except ValueError:
        return SortOrder.NEWEST


def bulk_notice(session: Session, params: Any) -> str | None:
    """Message after a bulk action, built from the redirect parameters."""
    template = BULK_MESSAGES.get(params.get("bulk") or "")
    if template is None:
        return None
    labels = labels_phrase(session, params.getlist("label_id"))
    message = template.format(labels=labels, count=int_value(params, "aantal", 0))
    follow_up = FOLLOW_UP_NOTICE if params.get("vervolg") else None
    parts = (message, rule_notice(params.get("regel")), follow_up)
    return " ".join(part for part in parts if part)


def labels_phrase(session: Session, label_ids: list[str]) -> str:
    """For example "Label 'Brood' is" or "Labels 'Brood' en 'Bakker' zijn"."""
    labels = [session.get(Label, int(value)) for value in label_ids if value.isdigit()]
    names = [f"'{label.name}'" for label in labels if label is not None] or ["'?'"]
    if len(names) == 1:
        return f"Label {names[0]} is"
    return f"Labels {', '.join(names[:-1])} en {names[-1]} zijn"


def rule_notice(outcome: str | None) -> str | None:
    """Message about saving the search as a label rule (an error text, or "opgeslagen")."""
    if not outcome:
        return None
    if outcome == "opgeslagen":
        return (
            "De zoekopdracht is opgeslagen als regel; nieuwe imports krijgen dit label automatisch."
        )
    return f"De regel is niet opgeslagen: {outcome}"
