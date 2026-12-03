"""FastAPI application factory. Start with: uvicorn --factory app.main:create_app"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.formparsers import MultiPartParser

from app.config import BYTES_PER_MB, Settings, load_settings
from app.db.session import create_db_engine, create_session_factory
from app.web.routes import (
    accounts,
    bulk,
    health,
    home,
    imports,
    labels,
    statistics,
    transactions,
)
from app.web.upload_store import PendingUploadStore

STATIC_DIR = Path(__file__).parent / "web" / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application. Expects the database to be migrated already."""
    settings = settings or load_settings()
    keep_uploads_in_memory(settings)
    app = FastAPI(title="Kasboek", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.session_factory = create_session_factory(create_db_engine(settings.db_path))
    app.state.upload_store = PendingUploadStore()
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    for module in (health, home, imports, bulk, transactions, labels, statistics, accounts):
        app.include_router(module.router)
    return app


def keep_uploads_in_memory(settings: Settings) -> None:
    """Stop the multipart parser from spooling uploads within the size limit to disk."""
    MultiPartParser.spool_max_size = settings.max_upload_bytes + BYTES_PER_MB
