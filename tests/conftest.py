"""Shared fixtures: every test gets its own temporary, migrated SQLite database."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.migrations import upgrade_to_head
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app

# The test client acts like a browser on Kasboek itself: allowed host, same origin.
LOCAL_URL = "http://localhost"


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Path of a freshly migrated database."""
    path = tmp_path / "kasboek.db"
    upgrade_to_head(path)
    return path


@pytest.fixture
def engine(db_path: Path) -> Iterator[Engine]:
    """Engine connected to the test database."""
    engine = create_db_engine(db_path)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """Database session on the test database."""
    with create_session_factory(engine)() as session:
        yield session


@pytest.fixture
def client(db_path: Path) -> Iterator[TestClient]:
    """HTTP client for the app, backed by the test database."""
    app = create_app(Settings(db_path=db_path))
    with TestClient(app, base_url=LOCAL_URL, headers={"Origin": LOCAL_URL}) as client:
        yield client
