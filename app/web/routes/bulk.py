"""Bulk labelling: add or remove a label on all search results or on selected rows."""

from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from app.db.queries import TransactionFilter
from app.services.label_service import (
    LabelError,
    bulk_add_label,
    bulk_remove_label,
    count_having_label,
    find_label_by_name,
    get_or_create_label,
)
from app.services.rule_service import RuleError, create_rule
from app.services.search_service import calculate_totals
from app.web.dependencies import DbSession
from app.web.filter_params import filter_from_params
from app.web.templating import templates

router = APIRouter(prefix="/transacties/bulk")

HTTP_SEE_OTHER = 303
ACTION_ADD = "toevoegen"
ACTION_REMOVE = "verwijderen"
SCOPE_SELECTED = "geselecteerd"
RULE_PARAM = "regel"
RULE_SAVED = "opgeslagen"


@dataclass(frozen=True)
class BulkRequest:
    """What the user asked for in the bulk form."""

    action: str
    label_name: str
    scope: str
    filter_query: str
    selected_ids: tuple[int, ...]
    save_rule: bool = False

    def target(self) -> TransactionFilter:
        """The transactions the action applies to."""
        if self.scope == SCOPE_SELECTED:
            return TransactionFilter(transaction_ids=self.selected_ids)
        return filter_from_params(QueryParams(self.filter_query)).search


def bulk_form(
    actie: Annotated[str, Form()],
    filter_query: Annotated[str, Form()] = "",
    label_name: Annotated[str, Form()] = "",
    scope: Annotated[str, Form()] = "alle",
    id: Annotated[list[int] | None, Form()] = None,
    regel: Annotated[str, Form()] = "",
) -> BulkRequest:
    """Read the bulk form fields."""
    label = " ".join(label_name.split())
    return BulkRequest(actie, label, scope, filter_query, tuple(id or ()), bool(regel))


@router.post("", response_model=None)
def confirm_bulk(
    request: Request, session: DbSession, form: Annotated[BulkRequest, Depends(bulk_form)]
) -> Response:
    """Show how many transactions the action will change, and ask for confirmation."""
    error = validation_error(session, form)
    if error:
        return back_to_list(form, f"fout={error}")
    target = form.target()
    label = find_label_by_name(session, form.label_name)
    context = {
        "form": form,
        "label": label,
        "total": calculate_totals(session, target).count,
        "already": count_having_label(session, target, label.id) if label else 0,
        "is_add": form.action == ACTION_ADD,
    }
    return templates.TemplateResponse(request, "bulk_confirm.html", context)


@router.post("/uitvoeren")
def run_bulk(
    session: DbSession, form: Annotated[BulkRequest, Depends(bulk_form)]
) -> RedirectResponse:
    """Carry out the confirmed bulk action and return to the list."""
    error = validation_error(session, form)
    if error:
        return back_to_list(form, f"fout={error}")
    try:
        label = get_or_create_label(session, form.label_name)
    except LabelError:
        return back_to_list(form, "fout=ongeldig_label")
    apply = bulk_add_label if form.action == ACTION_ADD else bulk_remove_label
    changed = apply(session, form.target(), label.id)
    outcome = "toegevoegd" if form.action == ACTION_ADD else "verwijderd"
    rule = rule_outcome(session, form, label.id)
    return back_to_list(form, f"bulk={outcome}&aantal={changed}&label_id={label.id}{rule}")


def rule_outcome(session: Session, form: BulkRequest, label_id: int) -> str:
    """Save the search as a rule when asked; returns the message parameter for the list."""
    if not (form.save_rule and form.action == ACTION_ADD and form.scope != SCOPE_SELECTED):
        return ""
    try:
        create_rule(session, label_id, form.target())
    except RuleError as error:
        session.rollback()
        return "&" + urlencode({RULE_PARAM: str(error)})
    return f"&{RULE_PARAM}={RULE_SAVED}"


def validation_error(session: Session, form: BulkRequest) -> str | None:
    """Error code for an unusable request, or None."""
    if form.action not in (ACTION_ADD, ACTION_REMOVE):
        return "ongeldige_actie"
    if not form.label_name:
        return "geen_label"
    if form.scope == SCOPE_SELECTED and not form.selected_ids:
        return "geen_selectie"
    if form.action == ACTION_REMOVE and find_label_by_name(session, form.label_name) is None:
        return "onbekend_label"
    return None


def back_to_list(form: BulkRequest, extra_query: str) -> RedirectResponse:
    """Redirect to the list with the same search and a message."""
    query = "&".join(part for part in (form.filter_query, extra_query) if part)
    return RedirectResponse(f"/transacties?{query}", status_code=HTTP_SEE_OTHER)
