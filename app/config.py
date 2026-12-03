"""Application settings, read from environment variables."""

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DB_PATH = "data/kasboek.db"
DEFAULT_MAX_UPLOAD_MB = 10
DEFAULT_LOG_LEVEL = "info"
BYTES_PER_MB = 1024 * 1024
SQLITE_URL_PREFIX = "sqlite:///"


@dataclass(frozen=True)
class Settings:
    """Runtime configuration of the application."""

    db_path: Path
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_MB * BYTES_PER_MB
    log_level: str = DEFAULT_LOG_LEVEL


def load_settings() -> Settings:
    """Build the settings from KASBOEK_* environment variables, with defaults."""
    upload_mb = int(os.environ.get("KASBOEK_MAX_UPLOAD_MB", DEFAULT_MAX_UPLOAD_MB))
    return Settings(
        db_path=Path(os.environ.get("KASBOEK_DB_PATH", DEFAULT_DB_PATH)),
        max_upload_bytes=upload_mb * BYTES_PER_MB,
        log_level=os.environ.get("KASBOEK_LOG_LEVEL", DEFAULT_LOG_LEVEL),
    )


def sqlite_url(db_path: Path) -> str:
    """Return the SQLAlchemy URL for a SQLite database file."""
    return f"{SQLITE_URL_PREFIX}{db_path}"
