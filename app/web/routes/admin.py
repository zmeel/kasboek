"""Beheer (administration): database information, backup download and starting over
with labels."""

import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from starlette.background import BackgroundTask

from app.config import Settings
from app.services.backup_service import backup_database, backup_filename, database_info
from app.services.label_service import delete_all_labels
from app.web.dependencies import DbSession
from app.web.templating import templates

router = APIRouter(prefix="/beheer")

SQLITE_MEDIA_TYPE = "application/vnd.sqlite3"
HTTP_SEE_OTHER = 303
DELETED_MESSAGE = "Verwijderd: {labels} labels, {tags} tags en {rules} labelregels."
NOT_CONFIRMED = "Vink eerst aan dat je alle labels, tags en regels wilt verwijderen."


@router.get("", response_class=HTMLResponse)
def admin_page(
    request: Request,
    session: DbSession,
    labels: int | None = None,
    tags: int = 0,
    rules: int = 0,
    fout: str = "",
) -> HTMLResponse:
    """What is in the database, the backup button and starting over with labels."""
    context = {
        "info": database_info(session, db_path(request)),
        "notice": deleted_notice(labels, tags, rules),
        "error": NOT_CONFIRMED if fout else None,
    }
    return templates.TemplateResponse(request, "admin.html", context)


def deleted_notice(labels: int | None, tags: int, rules: int) -> str | None:
    """Message after deleting all labels (the redirect carries the counts), or None."""
    if labels is None:
        return None
    return DELETED_MESSAGE.format(labels=labels, tags=tags, rules=rules)


@router.post("/labels-verwijderen")
def remove_all_labels(
    session: DbSession, bevestigd: Annotated[str, Form()] = ""
) -> RedirectResponse:
    """Delete every label, tag and label rule (only with the confirmation box ticked)."""
    if not bevestigd:
        return RedirectResponse("/beheer?fout=bevestiging", status_code=HTTP_SEE_OTHER)
    deleted = delete_all_labels(session)
    query = f"labels={deleted.labels}&tags={deleted.tags}&rules={deleted.rules}"
    return RedirectResponse(f"/beheer?{query}", status_code=HTTP_SEE_OTHER)


@router.get("/backup")
def download_backup(request: Request) -> FileResponse:
    """A consistent copy of the database as a download; the copy is removed afterwards."""
    folder = Path(tempfile.mkdtemp(prefix="kasboek-backup-"))
    filename = backup_filename(datetime.now())
    target = folder / filename
    backup_database(db_path(request), target)
    return FileResponse(
        target,
        media_type=SQLITE_MEDIA_TYPE,
        filename=filename,
        background=BackgroundTask(shutil.rmtree, folder, ignore_errors=True),
    )


def db_path(request: Request) -> Path:
    """Location of the database file."""
    settings: Settings = request.app.state.settings
    return settings.db_path
