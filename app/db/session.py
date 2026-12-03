"""Database engine and session setup for SQLite."""

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config import sqlite_url


def create_db_engine(db_path: Path) -> Engine:
    """Create an engine for the given SQLite file, creating its folder if needed."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(sqlite_url(db_path))
    event.listen(engine, "connect", apply_sqlite_pragmas)
    return engine


def apply_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enable foreign keys and write-ahead logging on every new connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a factory that creates sessions bound to the engine."""
    return sessionmaker(bind=engine, expire_on_commit=False)
