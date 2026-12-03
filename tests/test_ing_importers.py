"""Tests for the ING betaalrekening and spaarrekening importers."""

from datetime import date

import pytest

from app.importers.csv_reading import read_csv, to_record
from app.importers.ing_checking import COLUMNS as CHECKING_COLUMNS
from app.importers.ing_checking import IngCheckingImporter
from app.importers.ing_savings import COLUMNS as SAVINGS_COLUMNS
from app.importers.ing_savings import IngSavingsImporter
from app.importers.registry import UnknownFormatError, detect_importer

# Real rows from the ING exports, anonymised; masked savings digits replaced by made-up ones.
REAL_PIN_ROW = (
    '"20251231";"Pin  Utrecht Twijn UTRECHT NLD";"NL08INGB000XXXXXXX";"";"BA";"Af";"51,48";'
    '"Betaalautomaat";"Pasvolgnr: 901 31-12-2025 11:35 Transactie: P00886 Term: VY6LR9 '
    'Apple Pay Valutadatum: 31-12-2025";"6039,37";""'
)
REAL_TRANSFER_ROW = (
    '"20251230";"Oranje Spaarrekening";"NL08INGB000XXXXXXX";"";"GT";"Af";"1000,00";'
    '"Online bankieren";"Naar Oranje spaarrekening D1234567 Valutadatum: 30-12-2025";'
    '"6059,42";""'
)
REAL_SAVINGS_ROW = (
    '"2025-12-30";"Overboeking van betaalrekening NL08INGB000XXXXXXX";"D 123-4567";'
    '"Oranje Spaarrekening";"NL08INGB000XXXXXXX";"Bij";"1000,00";"EUR";"Inleg";"";"74000,00"'
)


def parse_checking(row: str) -> dict[str, str]:
    """One ING betaalrekening line as a record."""
    content = read_csv(header_line(CHECKING_COLUMNS) + row.encode())
    return to_record(content.header, content.rows[0])


def header_line(columns: list[str]) -> bytes:
    """A quoted, semicolon separated header line."""
    return (";".join(f'"{column}"' for column in columns) + "\n").encode()


def test_detects_both_ing_formats() -> None:
    assert detect_importer(CHECKING_COLUMNS).name == "ing_checking"
    assert detect_importer(SAVINGS_COLUMNS).name == "ing_savings"


def test_unknown_header_is_rejected() -> None:
    with pytest.raises(UnknownFormatError, match="Onbekend bestandsformaat"):
        detect_importer(["Datum", "Bedrag"])


def test_real_pin_payment() -> None:
    transaction = IngCheckingImporter().parse_row(parse_checking(REAL_PIN_ROW))
    assert transaction.booking_date == date(2025, 12, 31)
    assert transaction.amount_cents == -5148
    assert transaction.balance_after_cents == 603937
    assert transaction.account_number == "NL08INGB000XXXXXXX"
    assert transaction.counterparty_name == "Pin Utrecht Twijn UTRECHT NLD"
    assert transaction.counterparty_account is None
    assert transaction.transaction_code == "BA"
    assert transaction.transaction_type == "Betaalautomaat"
    assert transaction.bank_tag is None
    assert transaction.raw["Naam / Omschrijving"] == "Pin  Utrecht Twijn UTRECHT NLD"


def test_real_transfer_to_savings_gets_savings_number_as_counterparty() -> None:
    transaction = IngCheckingImporter().parse_row(parse_checking(REAL_TRANSFER_ROW))
    assert transaction.amount_cents == -100000
    assert transaction.counterparty_account == "D1234567"


@pytest.mark.parametrize(
    ("notes", "expected"),
    [
        ("Naar Oranje spaarrekening D 123-4567 Valutadatum: 30-12-2025", "D1234567"),
        ("Van Oranje spaarrekening D1234567 Valutadatum: 30-12-2025", "D1234567"),
        ("naar oranje spaarrekening d1234567", "D1234567"),
        ("Pasvolgnr: 901 Apple Pay", None),
    ],
)
def test_savings_number_is_taken_from_notes(notes: str, expected: str | None) -> None:
    row = parse_checking(REAL_TRANSFER_ROW)
    row["Mededelingen"] = notes
    assert IngCheckingImporter().parse_row(row).counterparty_account == expected


def test_counterparty_column_wins_over_notes() -> None:
    row = parse_checking(REAL_TRANSFER_ROW)
    row["Tegenrekening"] = "NL00 TEST 0000 0000 99"
    assert IngCheckingImporter().parse_row(row).counterparty_account == "NL00TEST0000000099"


def test_real_savings_deposit() -> None:
    content = read_csv(header_line(SAVINGS_COLUMNS) + REAL_SAVINGS_ROW.encode())
    transaction = IngSavingsImporter().parse_row(to_record(content.header, content.rows[0]))
    assert transaction.booking_date == date(2025, 12, 30)
    assert transaction.account_number == "D1234567"
    assert transaction.account_name == "Oranje Spaarrekening"
    assert transaction.counterparty_account == "NL08INGB000XXXXXXX"
    assert transaction.amount_cents == 100000
    assert transaction.balance_after_cents == 7400000
    assert transaction.transaction_type == "Inleg"
    assert transaction.notes is None


def test_negative_balance_is_parsed() -> None:
    row = parse_checking(REAL_PIN_ROW)
    row["Saldo na mutatie"] = "-504,50"
    assert IngCheckingImporter().parse_row(row).balance_after_cents == -50450


def test_empty_own_account_is_rejected() -> None:
    row = parse_checking(REAL_PIN_ROW)
    row["Rekening"] = ""
    with pytest.raises(ValueError, match="Rekening"):
        IngCheckingImporter().parse_row(row)
