"""DEGIRO rekeningoverzicht: detection, kinds of rows, skipped rows and currency conversion."""

from datetime import date

import pytest

from app.importers.base import BUY_TYPE, NormalizedTransaction, NumberedTransaction
from app.importers.csv_reading import column_names, read_csv
from app.importers.degiro_account import DegiroAccountImporter, classify
from app.importers.degiro_currency import convert_to_euro, euro_amounts
from app.importers.registry import detect_importer
from app.services.import_service import ParsedFile, parse_file
from tests.helpers import fixture_bytes

IMPORTER = DegiroAccountImporter()


def parsed() -> ParsedFile:
    """The synthetic DEGIRO fixture, parsed."""
    return parse_file("Account.csv", fixture_bytes("degiro_account.csv"))


def by_line(parsed_file: ParsedFile) -> dict[int, NormalizedTransaction]:
    """Parsed transactions by line number."""
    return {row.line_number: row.transaction for row in parsed_file.rows}


def test_header_is_detected() -> None:
    header = read_csv(fixture_bytes("degiro_account.csv")).header
    assert isinstance(detect_importer(header), DegiroAccountImporter)
    assert column_names(header)[7:11] == [
        "Mutatie",
        "Mutatie (vervolg)",
        "Saldo",
        "Saldo (vervolg)",
    ]


def test_english_header_gives_the_same_transactions() -> None:
    english = parse_file("Account.csv", fixture_bytes("degiro_account_english_header.csv"))
    dutch = parsed()
    assert isinstance(english.importer, DegiroAccountImporter)
    assert [row.fingerprint for row in english.rows] == [row.fingerprint for row in dutch.rows]
    assert (english.skipped, len(english.errors)) == (3, 1)
    assert english.rows[0].transaction.raw["Description"] == "Terugstorting"


def test_header_without_order_id_is_detected() -> None:
    header = read_csv(fixture_bytes("degiro_account.csv")).header
    assert IMPORTER.matches(header[:11])
    assert not IMPORTER.matches(["Datum", "Tijd", "Omschrijving"])


def test_unnamed_first_column_gets_a_name() -> None:
    assert column_names(["", "a", ""]) == ["Kolom 1", "a", "a (vervolg)"]


def test_rows_without_booking_are_skipped() -> None:
    result = parsed()
    assert result.skipped == 3
    assert result.rows_total == 15
    descriptions = [row.transaction.description for row in result.rows]
    assert "Degiro Cash Sweep Transfer" not in descriptions
    assert "Flatex Interest Income" not in descriptions


def test_kinds_and_internal_flags() -> None:
    rows = by_line(parsed())
    kinds = {line: (row.transaction_type, row.is_internal_transfer) for line, row in rows.items()}
    assert kinds[16] == ("Storting", True)
    assert kinds[14] == (BUY_TYPE, True)
    assert kinds[13] == ("Kosten", False)
    assert kinds[11] == ("Dividend", False)
    assert kinds[10] == ("Dividendbelasting", False)
    assert kinds[4] == ("Verkoop effecten", True)
    assert kinds[3] == ("Opname", True)


def test_fields_of_a_euro_row() -> None:
    buy = by_line(parsed())[14]
    assert (buy.account_number, buy.booking_date) == ("DEGIRO", date(2026, 1, 5))
    assert (buy.amount_cents, buy.currency, buy.balance_after_cents) == (-50000, "EUR", 50000)
    assert buy.counterparty_name == "VOORBEELD WERELD ETF"
    assert buy.counterparty_account is None
    assert buy.notes == "ISIN NL0000TEST01"


def test_foreign_rows_are_converted_with_the_exchange_rate() -> None:
    rows = by_line(parsed())
    dividend, costs, exchange = rows[9], rows[8], rows[7]
    assert (dividend.amount_cents, dividend.currency, dividend.balance_after_cents) == (
        719,
        "EUR",
        None,
    )
    assert dividend.notes == "ISIN IE0000TEST02; Oorspronkelijk USD 7,90, koers 1,1000"
    assert costs.amount_cents == -4
    assert (exchange.amount_cents, exchange.is_internal_transfer) == (-715, True)
    assert rows[6].amount_cents == 715


def test_euro_amounts_add_up_to_the_exchange() -> None:
    euro_total = sum(row.transaction.amount_cents for row in parsed().rows)
    assert euro_total == 51770


def test_foreign_rows_without_exchange_are_errors() -> None:
    errors = parsed().errors
    assert [error.line_number for error in errors] == [2]
    assert "nog niet omgerekend" in errors[0].message


def test_rounding_difference_goes_to_the_largest_amount() -> None:
    assert euro_amounts([333, 333, 334], 900, 1000) == [300, 300, 300]
    assert euro_amounts([500], 450, 1000) == [225]


def numbered(line: int, description: str, amount: int, currency: str) -> NumberedTransaction:
    """A parsed DEGIRO row at one fixed moment."""
    row = {
        "Datum": "03-03-2026",
        "Tijd": "15:30",
        "Product": "VOORBEELD",
        "ISIN": "",
        "Omschrijving": description,
        "FX": "1,1111" if currency == "USD" and description.startswith("Valuta") else "",
        "Mutatie": currency,
        "Mutatie (vervolg)": str(amount / 100).replace(".", ","),
        "Saldo": currency,
        "Saldo (vervolg)": "",
    }
    transaction = IMPORTER.parse_row(row)
    assert transaction is not None
    return NumberedTransaction(line, transaction)


def test_buying_abroad_converts_in_the_same_moment() -> None:
    rows = [
        numbered(2, "Valuta Debitering", -45000, "EUR"),
        numbered(3, "Valuta Creditering", 50000, "USD"),
        numbered(4, "Koop 5 @ 100 USD", -50000, "USD"),
    ]
    kept, errors = convert_to_euro(rows)
    assert errors == []
    assert [row.transaction.amount_cents for row in kept] == [-45000, 45000, -45000]


@pytest.mark.parametrize(
    ("description", "transaction_type", "is_internal"),
    [
        ("iDEAL storting", "Storting", True),
        ("Terugstorting", "Opname", True),
        ("Koop 3 @ 12,5 EUR", BUY_TYPE, True),
        ("Verkoop 3 @ 12,5 EUR", "Verkoop effecten", True),
        ("Dividend", "Dividend", False),
        ("Dividendbelasting", "Dividendbelasting", False),
        ("Flatex Interest Income", "Rente", False),
        ("DEGIRO Aansluitingskosten 2026", "Kosten", False),
        ("Valuta Creditering", "Valutawissel", True),
        ("Iets nieuws", "Overig", False),
        ("Buy 3 Example ETF@12,5 EUR", BUY_TYPE, True),
        ("Sell 3 Example ETF@12,5 EUR", "Verkoop effecten", True),
        ("iDEAL Deposit", "Storting", True),
        ("Withdrawal", "Opname", True),
        ("Dividend Tax", "Dividendbelasting", False),
        ("FX Debit", "Valutawissel", True),
        ("DEGIRO Transaction and/or third party fees", "Kosten", False),
    ],
)
def test_classify(description: str, transaction_type: str, is_internal: bool) -> None:
    kind = classify(description)
    assert (kind.transaction_type, kind.is_internal) == (transaction_type, is_internal)


def test_invalid_currency_is_an_error() -> None:
    with pytest.raises(ValueError, match="valuta"):
        numbered(2, "Dividend", 100, "")
