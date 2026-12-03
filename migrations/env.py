"""Alembic environment: runs migrations against the Kasboek SQLite database.

Migrations run WITHOUT foreign key enforcement. SQLite rebuilds a table to alter it
("batch" mode): with foreign keys on, dropping the old table would fail or even
cascade-delete linked rows. Afterwards PRAGMA foreign_key_check verifies integrity.
"""

import logging.config
from pathlib import Path

from alembic import context
from sqlalchemy import Connection, Engine, create_engine, text

from app.config import SQLITE_URL_PREFIX, load_settings, sqlite_url
from app.db.models import Base


def configure_logging() -> None:
    """Use the logging setup from alembic.ini, if there is one."""
    if context.config.config_file_name is not None:
        logging.config.fileConfig(context.config.config_file_name, disable_existing_loggers=False)


def database_path() -> Path:
    """The file given by the caller, or else KASBOEK_DB_PATH."""
    url = context.config.get_main_option("sqlalchemy.url")
    if url:
        return Path(url.removeprefix(SQLITE_URL_PREFIX))
    return load_settings().db_path


def migration_engine() -> Engine:
    """Plain SQLite engine: foreign keys are off by default on a new connection."""
    db_path = database_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(sqlite_url(db_path))


def run_migrations(connection: Connection) -> None:
    """Run all pending migrations, then refuse to commit broken references."""
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,  # SQLite needs batch mode for most ALTER TABLE changes
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()
        ensure_foreign_keys_intact(connection)


def ensure_foreign_keys_intact(connection: Connection) -> None:
    """Raise if any row points to a row that does not exist."""
    violations = connection.execute(text("PRAGMA foreign_key_check")).all()
    if violations:
        raise RuntimeError(f"Migration left broken references: {violations[:5]}")


def run_migrations_online() -> None:
    """Connect to the database and migrate it."""
    configure_logging()
    with migration_engine().connect() as connection:
        run_migrations(connection)


run_migrations_online()
