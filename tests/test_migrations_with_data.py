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
        for table, expected in {**ROWS_PER_TABLE, "transaction_labels": 0}.items():
            assert connection.execute(text(f"SELECT count(*) FROM {table}")).scalar() == expected
        labels = connection.execute(text("SELECT label_id, label_source FROM transactions")).all()
        violations = connection.execute(text("PRAGMA foreign_key_check")).all()
    engine.dispose()
    assert ([tuple(row) for row in labels], violations) == ([(1, "manual"), (1, "manual")], [])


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


def test_downgrade_from_version_5_keeps_transactions_and_accounts(tmp_path: Path) -> None:
    db_path = tmp_path / "old.db"
    command.upgrade(alembic_config(db_path), "0001")
    engine = create_db_engine(db_path)
    with engine.begin() as connection:
        insert_version_1_rows(connection)
    command.upgrade(alembic_config(db_path), "head")
    with engine.begin() as connection:
        insert_version_5_rows(connection)
    command.downgrade(alembic_config(db_path), "0004")
    with engine.connect() as connection:
        counts = [
            connection.execute(text(f"SELECT count(*) FROM {table}")).scalar()
            for table in ("accounts", "transactions")
        ]
        violations = connection.execute(text("PRAGMA foreign_key_check")).all()
    engine.dispose()
    assert (counts, violations) == ([1, 2], [])


def insert_version_5_rows(connection: Connection) -> None:
    """An alias number, a transaction flagged by the importer and a valuation."""
    statements = [
        "UPDATE accounts SET alias_number = 'NL00TEST0000000009' WHERE id = 1",
        "UPDATE transactions SET is_internal_by_import = 1 WHERE id = 1",
        "INSERT INTO account_valuations (account_id, valuation_date, positions_value_cents,"
        " source, created_at) VALUES (1, '2026-01-31', 1000, 'manual', '2026-01-31')",
    ]
    for statement in statements:
        connection.execute(text(statement))


def test_upgrade_to_version_6_keeps_one_label_and_two_levels(tmp_path: Path) -> None:
    db_path = tmp_path / "old.db"
    command.upgrade(alembic_config(db_path), "0005")
    engine = create_db_engine(db_path)
    with engine.begin() as connection:
        insert_version_1_rows(connection)
        insert_three_level_labels(connection)
    command.upgrade(alembic_config(db_path), "0006")
    with engine.connect() as connection:
        chosen = connection.execute(text("SELECT label_id FROM transactions ORDER BY id")).all()
        parents = connection.execute(text("SELECT id, parent_id FROM labels ORDER BY id")).all()
    engine.dispose()
    assert [row.label_id for row in chosen] == [3, 1]
    assert [tuple(row) for row in parents] == [(1, None), (2, 1), (3, 1)]


def insert_three_level_labels(connection: Connection) -> None:
    """Wonen (1) > Huur (2) > Kale huur (3); transaction 1 has Eten (1) and Kale huur (3)."""
    statements = [
        "INSERT INTO labels (id, name, parent_id, created_at) VALUES (2, 'Huur', 1, '2026-01-01')",
        "INSERT INTO labels (id, name, parent_id, created_at)"
        " VALUES (3, 'Kale huur', 2, '2026-01-01')",
        "INSERT INTO transaction_labels VALUES (1, 3, 'manual', '2026-01-02')",
    ]
    for statement in statements:
        connection.execute(text(statement))
