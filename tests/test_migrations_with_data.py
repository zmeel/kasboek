"""Migrations must keep existing data: upgrade a filled database step by step."""

from pathlib import Path

from alembic import command
from sqlalchemy import Connection, text

from app.db.migrations import alembic_config
from app.db.session import create_db_engine

ROWS_PER_TABLE = {"accounts": 1, "import_batches": 1, "transactions": 2, "labels": 1}


def test_upgrade_from_first_version_keeps_all_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "old.db"
    command.upgrade(alembic_config(db_path), "0001")
    engine = create_db_engine(db_path)
    with engine.begin() as connection:
        insert_version_1_rows(connection)
    command.upgrade(alembic_config(db_path), "head")
    with engine.connect() as connection:
        for table, expected in {**ROWS_PER_TABLE, "transaction_labels": 2}.items():
            assert connection.execute(text(f"SELECT count(*) FROM {table}")).scalar() == expected
        violations = connection.execute(text("PRAGMA foreign_key_check")).all()
    engine.dispose()
    assert violations == []


def test_downgrade_to_first_version_keeps_all_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "old.db"
    command.upgrade(alembic_config(db_path), "0001")
    engine = create_db_engine(db_path)
    with engine.begin() as connection:
        insert_version_1_rows(connection)
    command.upgrade(alembic_config(db_path), "head")
    command.downgrade(alembic_config(db_path), "0001")
    with engine.connect() as connection:
        counts = {
            table: connection.execute(text(f"SELECT count(*) FROM {table}")).scalar()
            for table in (*ROWS_PER_TABLE, "transaction_labels")
        }
    engine.dispose()
    assert counts == {**ROWS_PER_TABLE, "transaction_labels": 2}


def insert_version_1_rows(connection: Connection) -> None:
    """An account, a batch, two labelled transactions, using the version 0001 schema."""
    statements = [
        "INSERT INTO accounts (id, institution, account_number, account_type, created_at)"
        " VALUES (1, 'ING', 'NL00TEST0000000001', 'checking', '2026-01-01')",
        "INSERT INTO import_batches"
        " VALUES (1, 'a.csv', 'x', 'ing_checking', 2, 2, 0, 0, '2026-01-01')",
        "INSERT INTO labels (id, name, created_at) VALUES (1, 'Eten', '2026-01-01')",
    ]
    for transaction_id in (1, 2):
        statements.append(
            "INSERT INTO transactions (id, account_id, import_batch_id, booking_date, amount_cents,"
            " currency, fingerprint, raw_data, created_at)"
            f" VALUES ({transaction_id}, 1, 1, '2026-01-15', -100, 'EUR',"
            f" 'f{transaction_id}', '{{}}', '2026-01-01')"
        )
        statements.append(
            f"INSERT INTO transaction_labels VALUES ({transaction_id}, 1, 'manual', '2026-01-01')"
        )
    for statement in statements:
        connection.execute(text(statement))


def test_downgrade_from_version_4_removes_mirrors_and_manual_bookings(tmp_path: Path) -> None:
    db_path = tmp_path / "old.db"
    command.upgrade(alembic_config(db_path), "0001")
    engine = create_db_engine(db_path)
    with engine.begin() as connection:
        insert_version_1_rows(connection)
    command.upgrade(alembic_config(db_path), "head")
    with engine.begin() as connection:
        insert_version_4_rows(connection)
    command.downgrade(alembic_config(db_path), "0003")
    with engine.connect() as connection:
        remaining = connection.execute(text("SELECT id FROM transactions ORDER BY id")).all()
        violations = connection.execute(text("PRAGMA foreign_key_check")).all()
    engine.dispose()
    assert ([row.id for row in remaining], violations) == ([1, 2], [])


def insert_version_4_rows(connection: Connection) -> None:
    """A manual account with a mirror of transaction 1 and an interest booking."""
    statements = [
        "INSERT INTO accounts (id, institution, account_number, account_type, is_manual,"
        " created_at) VALUES (2, 'NN', 'NL00TEST0000000002', 'savings', 1, '2026-01-01')",
        "INSERT INTO transactions (id, account_id, import_batch_id, booking_date, amount_cents,"
        " currency, fingerprint, raw_data, origin, mirror_of_id, created_at)"
        " VALUES (3, 2, 1, '2026-01-15', 100, 'EUR', 'mirror:1', '{}', 'mirror', 1,"
        " '2026-01-01')",
        "INSERT INTO transactions (id, account_id, booking_date, amount_cents, currency,"
        " fingerprint, raw_data, origin, created_at)"
        " VALUES (4, 2, '2026-01-31', 5, 'EUR', 'manual:x', '{}', 'manual', '2026-01-01')",
    ]
    for statement in statements:
        connection.execute(text(statement))
