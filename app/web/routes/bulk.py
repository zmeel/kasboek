"""Bulk labelling: add or remove labels on all search results or on selected rows.

Several labels can be given at once, separated by commas.
"""

from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from app.db.models import Label
from app.db.queries import TransactionFilter
from app.services.label_service import (
    LabelError,
    bulk_add_labels,
    bulk_remove_labels,
    count_having_label,
    find_label_by_name,
    get_or_create_label,
)
from app.services.rule_service import RuleError, create_rule
from app.services.search_service import calculate_totals
from app.web.dependencies import DbSession
from app.web.filter_params import LABEL, UNLABELED, filter_from_params
from app.web.templating import templates

router = APIRouter(prefix="/transacties/bulk")

HTTP_SEE_OTHER = 303
ACTION_ADD = "toevoegen"
ACTION_REMOVE = "verwijderen"
SCOPE_SELECTED = "geselecteerd"
RULE_PARAM = "regel"
RULE_SAVED = "opgeslagen"
FOLLOW_UP_PARAM = "vervolg"
NAME_SEPARATOR = ","


@dataclass(frozen=True)
class BulkRequest:
    """What the user asked for in the bulk form."""

    action: str
    label_name: str  # as typed: one or more names separated by commas
    scope: str
    filter_query: str
    selected_ids: tuple[int, ...]
    save_rule: bool = False

    @property
    def label_names(self) -> list[str]:
        """The distinct label names (ignoring case), in the order given."""
        return distinct_names(self.label_name.split(NAME_SEPARATOR))

    def target(self) -> TransactionFilter:
        """The transactions the action applies to."""
        if self.scope == SCOPE_SELECTED:
            return TransactionFilter(transaction_ids=self.selected_ids)
        return filter_from_params(QueryParams(self.filter_query)).search


@dataclass(frozen=True)
class LabelChoice:
    """One label of the request, for the confirmation page."""

    name: str
    label: Label | None  # None for a label that will be created
    already: int  # how many target transactions already have it


def distinct_names(parts: list[str]) -> list[str]:
    """Trimmed, non-empty names without (case-insensitive) duplicates."""
    names: dict[str, str] = {}
    for part in parts:
        name = " ".join(part.split())
        if name:
            names.setdefault(name.casefold(), name)
    return list(names.values())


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
        return back_to_list(form.filter_query, f"fout={error}")
    target = form.target()
    context = {
        "form": form,
        "choices": label_choices(session, form, target),
        "total": calculate_totals(session, target).count,
        "is_add": form.action == ACTION_ADD,
    }
    return templates.TemplateResponse(request, "bulk_confirm.html", context)


def label_choices(
    session: Session, form: BulkRequest, target: TransactionFilter
) -> list[LabelChoice]:
    """Each requested label, whether it exists, and how many targets already have it."""
    choices = []
    for name in form.label_names:
        label = find_label_by_name(session, name)
        already = count_having_label(session, target, label.id) if label else 0
        choices.append(LabelChoice(name, label, already))
    return choices


@router.post("/uitvoeren")
def run_bulk(
    session: DbSession, form: Annotated[BulkRequest, Depends(bulk_form)]
) -> RedirectResponse:
    """Carry out the confirmed bulk action and return to the list."""
    error = validation_error(session, form)
    if error:
        return back_to_list(form.filter_query, f"fout={error}")
    try:
        label_ids = [get_or_create_label(session, name).id for name in form.label_names]
    except LabelError:
        return back_to_list(form.filter_query, "fout=ongeldig_label")
    apply = bulk_add_labels if form.action == ACTION_ADD else bulk_remove_labels
    changed = apply(session, form.target(), label_ids)
    outcome = "toegevoegd" if form.action == ACTION_ADD else "verwijderd"
    message = [("bulk", outcome), ("aantal", str(changed))]
    message += [("label_id", str(label_id)) for label_id in label_ids]
    message += rule_outcome(session, form, label_ids)
    return result_redirect(form, label_ids, message)


def result_redirect(
    form: BulkRequest, label_ids: list[int], message: list[tuple[str, str]]
) -> RedirectResponse:
    """Back to the list. After adding labels to transactions "without label", show them
    with their new labels instead, so another label can be added right away."""
    params = QueryParams(form.filter_query)
    if form.action != ACTION_ADD or not params.get(UNLABELED):
        return back_to_list(form.filter_query, urlencode(message))
    kept = [(key, value) for key, value in params.multi_items() if key != UNLABELED]
    kept += [(LABEL, str(label_id)) for label_id in label_ids]
    return back_to_list(urlencode(kept), urlencode([*message, (FOLLOW_UP_PARAM, "1")]))


def rule_outcome(
    session: Session, form: BulkRequest, label_ids: list[int]
) -> list[tuple[str, str]]:
    """Save the search as a rule per label when asked; returns the message parameter."""
    if not (form.save_rule and form.action == ACTION_ADD and form.scope != SCOPE_SELECTED):
        return []
    try:
        for label_id in label_ids:
            create_rule(session, label_id, form.target())
    except RuleError as error:
        session.rollback()
        return [(RULE_PARAM, str(error))]
    return [(RULE_PARAM, RULE_SAVED)]


def validation_error(session: Session, form: BulkRequest) -> str | None:
    """Error code for an unusable request, or None."""
    if form.action not in (ACTION_ADD, ACTION_REMOVE):
        return "ongeldige_actie"
    if not form.label_names:
        return "geen_label"
    if form.scope == SCOPE_SELECTED and not form.selected_ids:
        return "geen_selectie"
    if form.action == ACTION_REMOVE and not all_labels_exist(session, form.label_names):
        return "onbekend_label"
    return None


def all_labels_exist(session: Session, names: list[str]) -> bool:
    """True if every name is an existing label."""
    return all(find_label_by_name(session, name) is not None for name in names)


def back_to_list(filter_query: str, extra_query: str) -> RedirectResponse:
    """Redirect to the list with this search and a message."""
    query = "&".join(part for part in (filter_query, extra_query) if part)
    return RedirectResponse(f"/transacties?{query}", status_code=HTTP_SEE_OTHER)
