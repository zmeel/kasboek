"""Beheer (administration): database information and backup download."""

import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse
from starlette.background import BackgroundTask

from app.config import Settings
from app.services.backup_service import backup_database, backup_filename, database_info
from app.web.dependencies import DbSession
from app.web.templating import templates

router = APIRouter(prefix="/beheer")

SQLITE_MEDIA_TYPE = "application/vnd.sqlite3"


@router.get("", response_class=HTMLResponse)
def admin_page(request: Request, session: DbSession) -> HTMLResponse:
    """What is in the database, and the backup button."""
    context = {"info": database_info(session, db_path(request))}
    return templates.TemplateResponse(request, "admin.html", context)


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
