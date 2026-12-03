"""Import page: upload, preview, confirm, history and undo."""

from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.config import BYTES_PER_MB, Settings
from app.services.import_service import (
    delete_import_batch,
    list_import_batches,
    preview_import,
    run_import,
)
from app.services.rule_service import rule_label_count
from app.web.dependencies import DbSession
from app.web.templating import templates
from app.web.upload_store import PendingUploadStore

router = APIRouter(prefix="/importeren")

HTTP_BAD_REQUEST = 400
HTTP_SEE_OTHER = 303
ALLOWED_EXTENSION = ".csv"


@router.get("", response_class=HTMLResponse)
def import_page(
    request: Request, session: DbSession, geimporteerd: int | None = None, verwijderd: bool = False
) -> HTMLResponse:
    """Upload form and the history of earlier imports."""
    return render_import_page(request, session, imported_id=geimporteerd, deleted=verwijderd)


@router.post("", response_class=HTMLResponse)
def upload_file(
    request: Request, session: DbSession, file: Annotated[UploadFile, File()]
) -> HTMLResponse:
    """Check the upload and show what importing it would do."""
    try:
        content = read_upload(file, settings(request).max_upload_bytes)
        preview = preview_import(session, file.filename or "", content)
    except ValueError as error:
        return render_import_page(request, session, error=str(error))
    token = upload_store(request).add(preview.filename, content)
    context = {"preview": preview, "token": token}
    return templates.TemplateResponse(request, "import_preview.html", context)


@router.post("/bevestigen", response_model=None)
def confirm_import(request: Request, session: DbSession, token: Annotated[str, Form()]) -> Response:
    """Import the previewed file, then show the import page with the result."""
    upload = upload_store(request).take(token)
    if upload is None:
        message = "De upload is verlopen. Upload het bestand opnieuw."
        return render_import_page(request, session, error=message)
    try:
        batch = run_import(session, upload.filename, upload.content)
    except ValueError as error:
        return render_import_page(request, session, error=str(error))
    return RedirectResponse(f"/importeren?geimporteerd={batch.id}", status_code=HTTP_SEE_OTHER)


@router.post("/{batch_id}/verwijderen")
def delete_import(batch_id: int, session: DbSession) -> RedirectResponse:
    """Undo an import, including its transactions and labels."""
    delete_import_batch(session, batch_id)
    return RedirectResponse("/importeren?verwijderd=true", status_code=HTTP_SEE_OTHER)


def render_import_page(
    request: Request,
    session: DbSession,
    *,
    error: str | None = None,
    imported_id: int | None = None,
    deleted: bool = False,
) -> HTMLResponse:
    """The import page, optionally with an error or a result message."""
    batches = list_import_batches(session)
    context = {
        "batches": batches,
        "error": error,
        "imported": next((item for item in batches if item.batch.id == imported_id), None),
        "deleted": deleted,
        "rule_labels": rule_label_count(session, imported_id) if imported_id else 0,
        "max_upload_mb": settings(request).max_upload_bytes // BYTES_PER_MB,
    }
    status_code = HTTP_BAD_REQUEST if error else 200
    return templates.TemplateResponse(request, "imports.html", context, status_code=status_code)


def read_upload(file: UploadFile, max_bytes: int) -> bytes:
    """The uploaded bytes, if it is a CSV file within the size limit."""
    if not (file.filename or "").lower().endswith(ALLOWED_EXTENSION):
        raise ValueError("Alleen .csv-bestanden kunnen worden geïmporteerd.")
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError(f"Het bestand is groter dan {max_bytes // BYTES_PER_MB} MB.")
    if not content:
        raise ValueError("Het bestand is leeg.")
    return content


def settings(request: Request) -> Settings:
    """The application settings."""
    app_settings: Settings = request.app.state.settings
    return app_settings


def upload_store(request: Request) -> PendingUploadStore:
    """The store holding uploads that wait for confirmation."""
    store: PendingUploadStore = request.app.state.upload_store
    return store
