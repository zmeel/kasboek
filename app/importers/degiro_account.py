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

# The two unnamed columns hold the amount after the currency of "Mutatie" and "Saldo";
# csv_reading.column_names names them "Mutatie (vervolg)" and "Saldo (vervolg)".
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


# Checked in this order against the lowercased description; the first match wins.
KINDS_BY_TEXT: tuple[tuple[str, Kind], ...] = (
    ("valuta creditering", Kind(EXCHANGE_TYPE, is_internal=True)),
    ("valuta debitering", Kind(EXCHANGE_TYPE, is_internal=True)),
    ("terugstorting", Kind("Opname", is_internal=True)),
    ("storting", Kind("Storting", is_internal=True)),
    ("dividendbelasting", Kind("Dividendbelasting", is_internal=False)),
    ("dividend", Kind("Dividend", is_internal=False)),
    ("interest", Kind("Rente", is_internal=False)),
    ("rente", Kind("Rente", is_internal=False)),
    ("kosten", Kind("Kosten", is_internal=False)),
)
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
        """True for the Dutch DEGIRO rekeningoverzicht (the "Order Id" column may vary)."""
        return header[: len(COLUMNS_START)] == COLUMNS_START

    def parse_row(self, row: dict[str, str]) -> NormalizedTransaction | None:
        """Convert one row, or None for rows without a booking (empty, zero or sweep)."""
        description = clean_text(row["Omschrijving"]) or ""
        amount = parse_optional_amount(row[AMOUNT])
        if amount is None or amount == 0 or is_skipped(description):
            return None
        return booking(row, description, amount)

    def finish(
        self, rows: list[NumberedTransaction]
    ) -> tuple[list[NumberedTransaction], list[RowError]]:
        """Convert amounts in foreign currencies to euro."""
        return convert_to_euro(rows)


def booking(row: dict[str, str], description: str, amount: int) -> NormalizedTransaction:
    """The transaction of a row that holds a real money movement."""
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
        raw=dict(row),
        is_internal_transfer=kind.is_internal,
    )


def is_skipped(description: str) -> bool:
    """True for descriptions that are no booking for the user."""
    lowered = description.lower()
    return any(text in lowered for text in SKIPPED_DESCRIPTIONS)


def classify(description: str) -> Kind:
    """The kind of booking, judged by the description."""
    lowered = description.lower()
    if lowered.startswith("koop "):
        return BUY
    if lowered.startswith("verkoop "):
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
