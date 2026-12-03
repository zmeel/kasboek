"""DEGIRO rekeningoverzicht (Account.csv): the cash movements of a DEGIRO investment account.

The file holds every money movement: deposits, buying and selling shares, dividends, costs
and currency exchanges. Buying and selling only turns money into shares (or back), so
those rows are internal; the value of the shares themselves comes from valuations.
Amounts in foreign currencies are converted to euro in finish() (see degiro_currency).
"""

from dataclasses import dataclass

from app.importers.base import (
    BUY_TYPE,
    SELL_TYPE,
    NormalizedTransaction,
    NumberedTransaction,
    RowError,
)
from app.importers.degiro_currency import EURO, EXCHANGE_TYPE, convert_to_euro
from app.importers.fields import clean_text, parse_date, parse_optional_amount

# DEGIRO writes the header in the language of the website, the descriptions in the
# language of the account. The two unnamed columns hold the amount after the currency of
# "Mutatie"/"Change" and "Saldo"/"Balance"; csv_reading.column_names names them
# "<name> (vervolg)". Rows are read with the Dutch names (ENGLISH_TO_DUTCH).
COLUMNS_START = [
    "Datum",
    "Tijd",
    "Valutadatum",
    "Product",
    "ISIN",
    "Omschrijving",
    "FX",
    "Mutatie",
    "",
    "Saldo",
    "",
]
ENGLISH_TO_DUTCH = {
    "Date": "Datum",
    "Time": "Tijd",
    "Value date": "Valutadatum",
    "Description": "Omschrijving",
    "Change": "Mutatie",
    "Change (vervolg)": "Mutatie (vervolg)",
    "Balance": "Saldo",
    "Balance (vervolg)": "Saldo (vervolg)",
}
ENGLISH_COLUMNS_START = [
    "Date",
    "Time",
    "Value date",
    "Product",
    "ISIN",
    "Description",
    "FX",
    "Change",
    "",
    "Balance",
    "",
]
Row = dict[str, str]
AMOUNT = "Mutatie (vervolg)"
BALANCE = "Saldo (vervolg)"
ACCOUNT_NUMBER = "DEGIRO"
INSTITUTION = "DEGIRO"

# Moving money between DEGIRO and its partner bank's cash fund; no booking for the user.
SKIPPED_DESCRIPTIONS = ("cash sweep transfer",)


@dataclass(frozen=True)
class Kind:
    """How a DEGIRO description is booked."""

    transaction_type: str
    is_internal: bool


EXCHANGE = Kind(EXCHANGE_TYPE, is_internal=True)
WITHDRAWAL = Kind("Opname", is_internal=True)
DEPOSIT = Kind("Storting", is_internal=True)
DIVIDEND_TAX = Kind("Dividendbelasting", is_internal=False)
DIVIDEND = Kind("Dividend", is_internal=False)
INTEREST = Kind("Rente", is_internal=False)
COSTS = Kind("Kosten", is_internal=False)

# Checked in this order against the lowercased description (Dutch or English accounts);
# the first match wins.
KINDS_BY_TEXT: tuple[tuple[str, Kind], ...] = (
    ("valuta creditering", EXCHANGE),
    ("valuta debitering", EXCHANGE),
    ("fx credit", EXCHANGE),
    ("fx debit", EXCHANGE),
    ("currency credit", EXCHANGE),
    ("currency debit", EXCHANGE),
    ("terugstorting", WITHDRAWAL),
    ("withdrawal", WITHDRAWAL),
    ("storting", DEPOSIT),
    ("deposit", DEPOSIT),
    ("dividendbelasting", DIVIDEND_TAX),
    ("dividend tax", DIVIDEND_TAX),
    ("dividend", DIVIDEND),
    ("interest", INTEREST),
    ("rente", INTEREST),
    ("kosten", COSTS),
    ("costs", COSTS),
    ("fee", COSTS),
)
BUY_PREFIXES = ("koop ", "buy ")
SELL_PREFIXES = ("verkoop ", "sell ")
BUY = Kind(BUY_TYPE, is_internal=True)
SELL = Kind(SELL_TYPE, is_internal=True)
OTHER = Kind("Overig", is_internal=False)


class DegiroAccountImporter:
    """Importer for the DEGIRO rekeningoverzicht."""

    name = "degiro_account"
    display_name = "DEGIRO rekeningoverzicht"
    institution = INSTITUTION
    account_type = "investment"

    def matches(self, header: list[str]) -> bool:
        """True for the Dutch or English rekeningoverzicht (the "Order Id" column may vary)."""
        start = header[: len(COLUMNS_START)]
        return start in (COLUMNS_START, ENGLISH_COLUMNS_START)

    def parse_row(self, row: dict[str, str]) -> NormalizedTransaction | None:
        """Convert one row, or None for rows without a booking (empty, zero or sweep)."""
        columns = with_dutch_names(row)
        description = clean_text(columns["Omschrijving"]) or ""
        amount = parse_optional_amount(columns[AMOUNT])
        if amount is None or amount == 0 or is_skipped(description):
            return None
        return booking(columns, description, amount, raw=dict(row))

    def finish(
        self, rows: list[NumberedTransaction]
    ) -> tuple[list[NumberedTransaction], list[RowError]]:
        """Convert amounts in foreign currencies to euro."""
        return convert_to_euro(rows)


def with_dutch_names(row: dict[str, str]) -> dict[str, str]:
    """The row with Dutch column names, whatever the language of the header."""
    return {ENGLISH_TO_DUTCH.get(name, name): value for name, value in row.items()}


def booking(row: Row, description: str, amount: int, raw: Row) -> NormalizedTransaction:
    """The transaction of a row (with Dutch column names) that holds a money movement."""
    kind = classify(description)
    currency = require_currency(row["Mutatie"])
    return NormalizedTransaction(
        account_number=ACCOUNT_NUMBER,
        account_name=INSTITUTION,
        booking_date=parse_date(row["Datum"]),
        amount_cents=amount,
        currency=currency,
        counterparty_name=clean_text(row["Product"]) or INSTITUTION,
        counterparty_account=None,
        description=description,
        notes=isin_note(row["ISIN"]),
        transaction_code=None,
        transaction_type=kind.transaction_type,
        balance_after_cents=euro_balance(row, currency),
        bank_tag=None,
        raw=raw,
        is_internal_transfer=kind.is_internal,
    )


def is_skipped(description: str) -> bool:
    """True for descriptions that are no booking for the user."""
    lowered = description.lower()
    return any(text in lowered for text in SKIPPED_DESCRIPTIONS)


def classify(description: str) -> Kind:
    """The kind of booking, judged by the description."""
    lowered = description.lower()
    if lowered.startswith(BUY_PREFIXES):
        return BUY
    if lowered.startswith(SELL_PREFIXES):
        return SELL
    for text, kind in KINDS_BY_TEXT:
        if text in lowered:
            return kind
    return OTHER


def require_currency(value: str) -> str:
    """The three-letter currency code of the "Mutatie" column."""
    currency = value.strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise ValueError(f"Ongeldige valuta: {value!r}.")
    return currency


def euro_balance(row: dict[str, str], currency: str) -> int | None:
    """The cash balance after this row, only for euro rows (the account is kept in euro)."""
    if currency != EURO or row["Saldo"].strip().upper() != EURO:
        return None
    return parse_optional_amount(row[BALANCE])


def isin_note(isin: str) -> str | None:
    """The ISIN of the product as a note; never as counterparty account."""
    cleaned = clean_text(isin)
    return f"ISIN {cleaned}" if cleaned else None
