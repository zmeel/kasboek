"""Run Alembic migrations from Python (used by tests and tooling)."""

from pathlib import Path

from alembic import command
from alembic.config import Config

from app.config import sqlite_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"


def alembic_config(db_path: Path) -> Config:
    """Alembic configuration pointing at the given database file."""
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", sqlite_url(db_path))
    return config


def upgrade_to_head(db_path: Path) -> None:
    """Bring the database schema up to the latest migration."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    command.upgrade(alembic_config(db_path), "head")
