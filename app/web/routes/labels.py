"""Label and tag management: list, create, edit (rename), merge and delete."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db.models import DEFAULT_LABEL_COLOR, KIND_LABEL
from app.services.label_service import (
    LabelError,
    LabelInput,
    LabelOverview,
    create_label,
    delete_label,
    label_overviews,
    main_labels,
    merge_labels,
    tag_overviews,
    update_label,
)
from app.web.dependencies import DbSession
from app.web.templating import templates

router = APIRouter(prefix="/labels")

HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_SEE_OTHER = 303
MESSAGES = {
    "aangemaakt": "Aangemaakt.",
    "opgeslagen": "Opgeslagen.",
    "samengevoegd": "Samengevoegd.",
    "verwijderd": "Verwijderd.",
}


def label_form(
    name: Annotated[str, Form()],
    color: Annotated[str, Form()] = DEFAULT_LABEL_COLOR,
    parent_id: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    kind: Annotated[str, Form()] = KIND_LABEL,
) -> LabelInput:
    """Read the label form; an empty parent means a main label."""
    parent = int(parent_id) if parent_id.isdigit() else None
    return LabelInput(name, color, parent, description or None, kind)


@router.get("", response_class=HTMLResponse)
def label_list(request: Request, session: DbSession, melding: str = "") -> HTMLResponse:
    """All labels and tags with usage, plus the form for a new one."""
    return render_list(request, session, notice=MESSAGES.get(melding))


@router.post("", response_model=None)
def add_label(
    request: Request, session: DbSession, data: Annotated[LabelInput, Depends(label_form)]
) -> Response:
    """Create a label or tag."""
    try:
        create_label(session, data)
    except LabelError as error:
        return render_list(request, session, error=str(error), data=data)
    return RedirectResponse("/labels?melding=aangemaakt", status_code=HTTP_SEE_OTHER)


@router.get("/{label_id}", response_class=HTMLResponse)
def edit_page(request: Request, session: DbSession, label_id: int) -> HTMLResponse:
    """Edit, merge or delete one label or tag."""
    return render_edit(request, session, label_id)


@router.post("/{label_id}", response_model=None)
def save_label(
    request: Request,
    session: DbSession,
    label_id: int,
    data: Annotated[LabelInput, Depends(label_form)],
) -> Response:
    """Save changes, including a new name."""
    try:
        update_label(session, label_id, data)
    except LabelError as error:
        session.rollback()
        return render_edit(request, session, label_id, error=str(error))
    return RedirectResponse("/labels?melding=opgeslagen", status_code=HTTP_SEE_OTHER)


@router.post("/{label_id}/samenvoegen", response_model=None)
def merge_label(
    request: Request, session: DbSession, label_id: int, target_id: Annotated[int, Form()]
) -> Response:
    """Merge this label or tag into the chosen one."""
    try:
        merge_labels(session, label_id, target_id)
    except LabelError as error:
        return render_edit(request, session, label_id, error=str(error))
    return RedirectResponse("/labels?melding=samengevoegd", status_code=HTTP_SEE_OTHER)


@router.post("/{label_id}/verwijderen")
def remove_label(session: DbSession, label_id: int) -> RedirectResponse:
    """Delete the label or tag; transactions stay, only the label or tag goes."""
    try:
        delete_label(session, label_id)
    except LabelError as error:
        raise HTTPException(status_code=HTTP_NOT_FOUND, detail=str(error)) from error
    return RedirectResponse("/labels?melding=verwijderd", status_code=HTTP_SEE_OTHER)


def render_list(
    request: Request,
    session: Session,
    *,
    notice: str | None = None,
    error: str | None = None,
    data: LabelInput | None = None,
) -> HTMLResponse:
    """The label list page."""
    labels = label_overviews(session)
    context: dict[str, Any] = {
        "labels": labels,
        "main_labels": main_labels(labels),
        "tags": tag_overviews(session),
        "notice": notice,
        "error": error,
        "data": data or LabelInput(name=""),
    }
    status_code = HTTP_BAD_REQUEST if error else 200
    return templates.TemplateResponse(request, "labels.html", context, status_code=status_code)


def render_edit(
    request: Request, session: Session, label_id: int, error: str | None = None
) -> HTMLResponse:
    """The edit page of one label or tag."""
    labels = label_overviews(session)
    tags = tag_overviews(session)
    current = find_overview([*labels, *tags], label_id)
    context = {
        "current": current,
        "parents": [item for item in main_labels(labels) if item.label.id != label_id],
        "merge_targets": merge_targets(current, labels, tags),
        "error": error,
    }
    status_code = HTTP_BAD_REQUEST if error else 200
    return templates.TemplateResponse(request, "label_edit.html", context, status_code=status_code)


def merge_targets(
    current: LabelOverview, labels: list[LabelOverview], tags: list[LabelOverview]
) -> list[LabelOverview]:
    """Labels or tags (the same kind) this one can be merged into."""
    if current.label.is_tag:
        return [item for item in tags if item.label.id != current.label.id]
    allowed = main_labels(labels) if current.label.children else labels
    return [
        item
        for item in allowed
        if item.label.id != current.label.id and item.label.parent_id != current.label.id
    ]


def find_overview(overviews: list[LabelOverview], label_id: int) -> LabelOverview:
    """The overview of one label, or a 404 page."""
    for overview in overviews:
        if overview.label.id == label_id:
            return overview
    raise HTTPException(status_code=HTTP_NOT_FOUND, detail="Label of tag niet gevonden")
