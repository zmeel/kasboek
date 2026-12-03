"""Alembic environment: runs migrations against the Kasboek SQLite database."""

import logging.config
from pathlib import Path

from alembic import context
from sqlalchemy import Connection, Engine

from app.config import SQLITE_URL_PREFIX, load_settings
from app.db.models import Base
from app.db.session import create_db_engine


def configure_logging() -> None:
    """Use the logging setup from alembic.ini, if there is one."""
    if context.config.config_file_name is not None:
        logging.config.fileConfig(context.config.config_file_name, disable_existing_loggers=False)


def migration_engine() -> Engine:
    """Engine for the URL given by the caller, or else for KASBOEK_DB_PATH."""
    url = context.config.get_main_option("sqlalchemy.url")
    if url:
        return create_db_engine(Path(url.removeprefix(SQLITE_URL_PREFIX)))
    return create_db_engine(load_settings().db_path)


def run_migrations(connection: Connection) -> None:
    """Run all pending migrations on an open connection."""
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,  # SQLite needs batch mode for ALTER TABLE
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Connect to the database and migrate it."""
    configure_logging()
    with migration_engine().connect() as connection:
        run_migrations(connection)


run_migrations_online()
