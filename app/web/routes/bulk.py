"""Bulk labelling on all search results or on selected rows.

A label replaces the current label of the transactions (a transaction has one label);
tags are added or removed, several at once separated by commas.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from app.db.models import KIND_LABEL, KIND_TAG, Label
from app.db.queries import TransactionFilter
from app.services.label_service import (
    LabelError,
    bulk_add_tags,
    bulk_clear_label,
    bulk_remove_tags,
    bulk_set_label,
    count_having_tag,
    find_label_by_name,
    get_or_create_label,
    label_counts,
)
from app.services.rule_service import RuleError, create_rule
from app.services.search_service import calculate_totals
from app.web.dependencies import DbSession
from app.web.filter_params import LABEL, UNLABELED, filter_from_params
from app.web.templating import templates

router = APIRouter(prefix="/transacties/bulk")

HTTP_SEE_OTHER = 303
SET_LABEL = "label_geven"
CLEAR_LABEL = "label_weghalen"
ADD_TAGS = "tags_toevoegen"
REMOVE_TAGS = "tags_verwijderen"
SCOPE_SELECTED = "geselecteerd"
RULE_PARAM = "regel"
RULE_SAVED = "opgeslagen"
FOLLOW_UP_PARAM = "vervolg"
NAME_SEPARATOR = ","

Message = list[tuple[str, str]]


@dataclass(frozen=True)
class BulkRequest:
    """What the user asked for in the bulk form."""

    action: str
    label_name: str
    tag_text: str  # as typed: one or more tag names separated by commas
    scope: str
    filter_query: str
    selected_ids: tuple[int, ...]
    save_rule: bool = False

    @property
    def tag_names(self) -> list[str]:
        """The distinct tag names (ignoring case), in the order given."""
        return distinct_names(self.tag_text.split(NAME_SEPARATOR))

    @property
    def can_save_rule(self) -> bool:
        """Giving a label or adding tags to a search can also become a rule."""
        return self.action in (SET_LABEL, ADD_TAGS) and self.scope != SCOPE_SELECTED

    def target(self) -> TransactionFilter:
        """The transactions the action applies to."""
        if self.scope == SCOPE_SELECTED:
            return TransactionFilter(transaction_ids=self.selected_ids)
        return filter_from_params(QueryParams(self.filter_query)).search


@dataclass(frozen=True)
class TagChoice:
    """One tag of the request, for the confirmation page."""

    name: str
    tag: Label | None  # None for a tag that will be created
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
    tag_names: Annotated[str, Form()] = "",
    scope: Annotated[str, Form()] = "alle",
    id: Annotated[list[int] | None, Form()] = None,
    regel: Annotated[str, Form()] = "",
) -> BulkRequest:
    """Read the bulk form fields."""
    label = " ".join(label_name.split())
    return BulkRequest(actie, label, tag_names, scope, filter_query, tuple(id or ()), bool(regel))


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
        "total": calculate_totals(session, target).count,
        **action_details(session, form, target),
    }
    return templates.TemplateResponse(request, "bulk_confirm.html", context)


def action_details(
    session: Session, form: BulkRequest, target: TransactionFilter
) -> dict[str, Any]:
    """What the confirmation page shows about the label or the tags."""
    if form.action in (SET_LABEL, CLEAR_LABEL):
        label = find_label_by_name(session, form.label_name) if form.action == SET_LABEL else None
        return {
            "label": label,
            "counts": label_counts(session, target, label.id if label else None),
        }
    choices = []
    for name in form.tag_names:
        tag = find_label_by_name(session, name)
        choices.append(
            TagChoice(name, tag, count_having_tag(session, target, tag.id) if tag else 0)
        )
    return {"choices": choices}


@router.post("/uitvoeren")
def run_bulk(
    session: DbSession, form: Annotated[BulkRequest, Depends(bulk_form)]
) -> RedirectResponse:
    """Carry out the confirmed bulk action and return to the list."""
    error = validation_error(session, form)
    if error:
        return back_to_list(form.filter_query, f"fout={error}")
    try:
        message, given_ids = RUNNERS[form.action](session, form)
    except LabelError:
        return back_to_list(form.filter_query, "fout=ongeldig_label")
    message += rule_outcome(session, form, given_ids)
    return result_redirect(form, given_ids, message)


def run_set_label(session: Session, form: BulkRequest) -> tuple[Message, list[int]]:
    """Give the label (an existing or a new one); returns the message and the label id."""
    label = get_or_create_label(session, form.label_name, KIND_LABEL)
    changed = bulk_set_label(session, form.target(), label.id)
    return outcome(SET_LABEL, changed, [label.id]), [label.id]


def run_clear_label(session: Session, form: BulkRequest) -> tuple[Message, list[int]]:
    """Remove the label from the transactions."""
    return outcome(CLEAR_LABEL, bulk_clear_label(session, form.target()), []), []


def run_add_tags(session: Session, form: BulkRequest) -> tuple[Message, list[int]]:
    """Add the tags (existing or new ones); returns the message and the tag ids."""
    tag_ids = [get_or_create_label(session, name, KIND_TAG).id for name in form.tag_names]
    added = bulk_add_tags(session, form.target(), tag_ids)
    return outcome(ADD_TAGS, added, tag_ids), tag_ids


def run_remove_tags(session: Session, form: BulkRequest) -> tuple[Message, list[int]]:
    """Remove the (existing) tags from the transactions."""
    tags = [find_label_by_name(session, name) for name in form.tag_names]
    tag_ids = [tag.id for tag in tags if tag is not None]
    removed = bulk_remove_tags(session, form.target(), tag_ids)
    return outcome(REMOVE_TAGS, removed, tag_ids), []


RUNNERS: dict[str, Callable[[Session, BulkRequest], tuple[Message, list[int]]]] = {
    SET_LABEL: run_set_label,
    CLEAR_LABEL: run_clear_label,
    ADD_TAGS: run_add_tags,
    REMOVE_TAGS: run_remove_tags,
}


def outcome(action: str, count: int, label_ids: list[int]) -> Message:
    """The redirect parameters that describe what happened."""
    return [("bulk", action), ("aantal", str(count))] + [
        ("label_id", str(label_id)) for label_id in label_ids
    ]


def result_redirect(form: BulkRequest, label_ids: list[int], message: Message) -> RedirectResponse:
    """Back to the list. After giving a label to transactions "without label", show them
    with their new label instead, so tags can be added right away."""
    params = QueryParams(form.filter_query)
    if form.action != SET_LABEL or not params.get(UNLABELED):
        return back_to_list(form.filter_query, urlencode(message))
    kept = [(key, value) for key, value in params.multi_items() if key != UNLABELED]
    kept += [(LABEL, str(label_id)) for label_id in label_ids]
    return back_to_list(urlencode(kept), urlencode([*message, (FOLLOW_UP_PARAM, "1")]))


def rule_outcome(session: Session, form: BulkRequest, label_ids: list[int]) -> Message:
    """Save the search as a rule per label or tag when asked; returns the message parameter."""
    if not (form.save_rule and form.can_save_rule):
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
    if form.action not in RUNNERS:
        return "ongeldige_actie"
    if form.scope == SCOPE_SELECTED and not form.selected_ids:
        return "geen_selectie"
    if form.action == SET_LABEL:
        return name_error(session, [form.label_name], KIND_LABEL, must_exist=False)
    if form.action in (ADD_TAGS, REMOVE_TAGS):
        return name_error(session, form.tag_names, KIND_TAG, must_exist=form.action == REMOVE_TAGS)
    return None


def name_error(session: Session, names: list[str], kind: str, must_exist: bool) -> str | None:
    """Error code when names are missing, unknown (must_exist) or of the other kind."""
    if not any(names):
        return f"geen_{kind}"
    for name in names:
        existing = find_label_by_name(session, name)
        if existing is None and must_exist:
            return f"onbekende_{kind}"
        if existing is not None and existing.kind != kind:
            return f"geen_maar_{existing.kind}"
    return None


def back_to_list(filter_query: str, extra_query: str) -> RedirectResponse:
    """Redirect to the list with this search and a message."""
    query = "&".join(part for part in (filter_query, extra_query) if part)
    return RedirectResponse(f"/transacties?{query}", status_code=HTTP_SEE_OTHER)
