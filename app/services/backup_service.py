"""Database backup: a consistent copy of the SQLite file, plus what it contains.

The copy uses SQLite's online backup, so it is correct even while the app is writing.
To restore: stop the app, replace data/kasboek.db with the backup, start the app again.
"""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.db.models import Account, ImportBatch, Label, LabelRule, Transaction


@dataclass(frozen=True)
class DatabaseInfo:
    """Size and contents of the database."""

    size_bytes: int
    transaction_count: int
    account_count: int
    label_count: int
    rule_count: int
    import_count: int
    first_date: date | None
    last_date: date | None


def backup_database(db_path: Path, target: Path) -> None:
    """Write a consistent copy of the database to the target file."""
    with (
        closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as source,
        closing(sqlite3.connect(target)) as copy,
    ):
        source.backup(copy)


def backup_filename(now: datetime) -> str:
    """For example "kasboek-backup-2026-12-03-1405.db"."""
    return f"kasboek-backup-{now:%Y-%m-%d-%H%M}.db"


def database_info(session: Session, db_path: Path) -> DatabaseInfo:
    """Size of the file and the number of rows per kind."""
    first_date, last_date = session.execute(
        select(func.min(Transaction.booking_date), func.max(Transaction.booking_date))
    ).one()
    return DatabaseInfo(
        size_bytes=db_path.stat().st_size if db_path.exists() else 0,
        transaction_count=count_rows(session, Transaction.id),
        account_count=count_rows(session, Account.id),
        label_count=count_rows(session, Label.id),
        rule_count=count_rows(session, LabelRule.id),
        import_count=count_rows(session, ImportBatch.id),
        first_date=first_date,
        last_date=last_date,
    )


def count_rows(session: Session, column: InstrumentedAttribute[int]) -> int:
    """Number of rows in the table of the (primary key) column."""
    return session.scalar(select(func.count(column))) or 0
