"""FastAPI application factory. Start with: uvicorn --factory app.main:create_app"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import Settings, load_settings
from app.db.session import create_db_engine, create_session_factory
from app.web.routes import health, home

STATIC_DIR = Path(__file__).parent / "web" / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application. Expects the database to be migrated already."""
    settings = settings or load_settings()
    app = FastAPI(title="Kasboek", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.session_factory = create_session_factory(create_db_engine(settings.db_path))
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(health.router)
    app.include_router(home.router)
    return app
