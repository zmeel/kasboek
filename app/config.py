"""Application settings, read from environment variables."""

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DB_PATH = "data/kasboek.db"
DEFAULT_MAX_UPLOAD_MB = 10
DEFAULT_LOG_LEVEL = "info"
# Always allowed, also for the container health check on 127.0.0.1.
LOCAL_HOSTS = ("127.0.0.1", "localhost")
HOST_SEPARATOR = ","
BYTES_PER_MB = 1024 * 1024
SQLITE_URL_PREFIX = "sqlite:///"


@dataclass(frozen=True)
class Settings:
    """Runtime configuration of the application."""

    db_path: Path
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_MB * BYTES_PER_MB
    log_level: str = DEFAULT_LOG_LEVEL
    allowed_hosts: tuple[str, ...] = LOCAL_HOSTS  # host names the app answers to


def load_settings() -> Settings:
    """Build the settings from KASBOEK_* environment variables, with defaults."""
    upload_mb = int(os.environ.get("KASBOEK_MAX_UPLOAD_MB", DEFAULT_MAX_UPLOAD_MB))
    return Settings(
        db_path=Path(os.environ.get("KASBOEK_DB_PATH", DEFAULT_DB_PATH)),
        max_upload_bytes=upload_mb * BYTES_PER_MB,
        log_level=os.environ.get("KASBOEK_LOG_LEVEL", DEFAULT_LOG_LEVEL),
        allowed_hosts=parse_allowed_hosts(os.environ.get("KASBOEK_ALLOWED_HOSTS", "")),
    )


def parse_allowed_hosts(text: str) -> tuple[str, ...]:
    """The local host names plus the comma-separated names in text (lowercase, no doubles)."""
    names = [name.strip().lower() for name in text.split(HOST_SEPARATOR)]
    hosts = dict.fromkeys([*LOCAL_HOSTS, *names])
    hosts.pop("", None)
    return tuple(hosts)


def sqlite_url(db_path: Path) -> str:
    """Return the SQLAlchemy URL for a SQLite database file."""
    return f"{SQLITE_URL_PREFIX}{db_path}"
