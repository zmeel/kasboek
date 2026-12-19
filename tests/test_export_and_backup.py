"""CSV export of a search, and the database backup."""

import csv
import io
import sqlite3
from datetime import date, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.models import KIND_TAG
from app.db.queries import TransactionFilter
from app.money import format_plain_amount
from app.services.backup_service import backup_database, backup_filename, database_info
from app.services.export_service import HEADER, export_csv, safe_text
from tests.factories import attach, make_label, make_transaction


def read_csv(text: str) -> list[list[str]]:
    """Rows of exported CSV text (without the byte order mark)."""
    assert text.startswith("﻿")
    return list(csv.reader(io.StringIO(text[1:]), delimiter=";"))


def seed(session: Session) -> None:
    """Two transactions; the first with label, tags and a formula-like description."""
    first = make_transaction(
        session,
        booking_date=date(2026, 1, 5),
        amount_cents=-123456,
        description="=HYPERLINK(1)",
        counterparty_name="Bakker; Zn",
        balance_after_cents=-50,
    )
    attach(session, first, make_label(session, "Bakker", parent=make_label(session, "Eten")))
    attach(session, first, make_label(session, "zaterdag", kind=KIND_TAG))
    attach(session, first, make_label(session, "Brood", kind=KIND_TAG))
    make_transaction(
        session, booking_date=date(2026, 2, 1), amount_cents=300000, description="Loon"
    )
    session.commit()


def test_export_contains_all_columns(session: Session) -> None:
    seed(session)
    rows = read_csv(export_csv(session, TransactionFilter()))
    assert rows[0] == HEADER
    first = dict(zip(HEADER, rows[1], strict=True))
    assert first["Datum"] == "05-01-2026"
    assert first["Bedrag"] == "-1234,56"
    assert first["Saldo na mutatie"] == "-0,50"
    assert first["Tegenpartij"] == "Bakker; Zn"
    assert first["Omschrijving"] == "'=HYPERLINK(1)"
    assert (first["Label"], first["Tags"]) == ("Eten / Bakker", "Brood, zaterdag")
    assert first["Interne overboeking"] == "nee"
    assert rows[2][HEADER.index("Bedrag")] == "3000,00"


def test_export_follows_the_search(session: Session) -> None:
    seed(session)
    rows = read_csv(export_csv(session, TransactionFilter(text="loon")))
    assert [row[HEADER.index("Omschrijving")] for row in rows[1:]] == ["Loon"]


def test_formula_starts_are_neutralised() -> None:
    for text in ("=1+1", "+31", "-2", "@SUM", "\tx"):
        assert safe_text(text) == "'" + text
    assert safe_text("Albert Heijn") == "Albert Heijn"
    assert safe_text(None) == ""


def test_plain_amount() -> None:
    assert [format_plain_amount(cents) for cents in (0, 5, -5, 123456)] == [
        "0,00",
        "0,05",
        "-0,05",
        "1234,56",
    ]


def test_export_download(client: TestClient, session: Session) -> None:
    seed(session)
    response = client.get("/transacties/export?q=loon")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert 'filename="kasboek-transacties-' in response.headers["content-disposition"]
    assert len(read_csv(response.text)) == 2


def test_transaction_page_links_to_export(client: TestClient, session: Session) -> None:
    seed(session)
    assert 'href="/transacties/export?q=loon"' in client.get("/transacties?q=loon").text


def test_backup_is_a_complete_copy(session: Session, db_path: Path, tmp_path: Path) -> None:
    seed(session)
    target = tmp_path / "copy.db"
    backup_database(db_path, target)
    with sqlite3.connect(target) as copy:
        assert copy.execute("SELECT count(*) FROM transactions").fetchone() == (2,)
        assert copy.execute("SELECT version_num FROM alembic_version").fetchone() is not None


def test_backup_filename() -> None:
    assert backup_filename(datetime(2026, 12, 3, 14, 5)) == "kasboek-backup-2026-12-03-1405.db"


def test_database_info(session: Session, db_path: Path) -> None:
    seed(session)
    info = database_info(session, db_path)
    assert (info.transaction_count, info.label_count, info.account_count) == (2, 4, 1)
    assert (info.first_date, info.last_date) == (date(2026, 1, 5), date(2026, 2, 1))
    assert info.size_bytes > 0


def test_backup_download(client: TestClient, session: Session) -> None:
    seed(session)
    page = client.get("/beheer")
    assert "Backup downloaden" in page.text
    response = client.get("/beheer/backup")
    assert response.status_code == 200
    assert response.content.startswith(b"SQLite format 3\x00")
    assert "kasboek-backup-" in response.headers["content-disposition"]


def test_delete_all_labels_needs_confirmation(client: TestClient, session: Session) -> None:
    seed(session)
    refused = client.post("/beheer/labels-verwijderen")
    assert "Vink eerst aan" in refused.text
    assert database_info(session, Path(":memory:")).label_count == 4


def test_delete_all_labels_from_admin_page(client: TestClient, session: Session) -> None:
    seed(session)
    page = client.get("/beheer")
    assert "<title>Beheer · Kasboek</title>" in page.text
    assert page.text.count("Opnieuw beginnen met labelen") == 1
    done = client.post("/beheer/labels-verwijderen", data={"bevestigd": "1"})
    assert "Verwijderd: 2 labels, 2 tags en 0 labelregels." in done.text
    session.expire_all()
    info = database_info(session, Path(":memory:"))
    assert (info.label_count, info.transaction_count) == (0, 2)
