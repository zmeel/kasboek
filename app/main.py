"""FastAPI application factory. Start with: uvicorn --factory app.main:create_app"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session, sessionmaker
from starlette.formparsers import MultiPartParser

from app.config import BYTES_PER_MB, Settings, load_settings
from app.db.session import create_db_engine, create_session_factory
from app.services.transfer_service import mark_internal_transfers
from app.web.routes import (
    accounts,
    admin,
    bulk,
    health,
    home,
    imports,
    labels,
    manual_accounts,
    rules,
    statistics,
    transactions,
    valuations,
)
from app.web.security import install_security
from app.web.upload_store import PendingUploadStore

STATIC_DIR = Path(__file__).parent / "web" / "static"
ROUTE_MODULES = (
    health,
    home,
    imports,
    bulk,
    transactions,
    labels,
    statistics,
    accounts,
    manual_accounts,
    valuations,
    rules,
    admin,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application. Expects the database to be migrated already."""
    settings = settings or load_settings()
    keep_uploads_in_memory(settings)
    app = FastAPI(title="Kasboek", docs_url=None, redoc_url=None)
    app.state.settings = settings
    install_security(app, settings)
    app.state.session_factory = create_session_factory(create_db_engine(settings.db_path))
    refresh_derived_data(app.state.session_factory)
    app.state.upload_store = PendingUploadStore()
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    for module in ROUTE_MODULES:
        app.include_router(module.router)
    return app


def refresh_derived_data(session_factory: sessionmaker[Session]) -> None:
    """Recompute internal transfers and mirror bookings, so an upgraded database is complete
    right away (for example mirrors of manual accounts that existed before mirrors did)."""
    with session_factory() as session:
        mark_internal_transfers(session)
        session.commit()


def keep_uploads_in_memory(settings: Settings) -> None:
    """Stop the multipart parser from spooling uploads within the size limit to disk."""
    MultiPartParser.spool_max_size = settings.max_upload_bytes + BYTES_PER_MB
