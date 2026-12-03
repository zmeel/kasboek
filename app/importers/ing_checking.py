"""ING betaalrekening (checking account) CSV export."""

import re

from app.importers.base import NormalizedTransaction, NumberedTransaction, RowError, unchanged
from app.importers.fields import (
    clean_text,
    normalize_account_number,
    parse_date,
    parse_optional_amount,
    parse_signed_amount,
)

COLUMNS = [
    "Datum",
    "Naam / Omschrijving",
    "Rekening",
    "Tegenrekening",
    "Code",
    "Af Bij",
    "Bedrag (EUR)",
    "Mutatiesoort",
    "Mededelingen",
    "Saldo na mutatie",
    "Tag",
]
CURRENCY = "EUR"

# Transfers to/from the own ING savings account have an empty "Tegenrekening";
# the savings account number only appears in the notes, e.g.
# "Naar Oranje spaarrekening D12345678 Valutadatum: 30-12-2025".
_SAVINGS_TRANSFER = re.compile(
    r"\b(?:naar|van)\b[\w ]*?spaarrekening\s+(?P<number>[A-Z]\s?\d[\d-]*)",
    re.IGNORECASE,
)


class IngCheckingImporter:
    """Importer for the ING betaalrekening export."""

    name = "ing_checking"
    display_name = "ING betaalrekening"
    institution = "ING"
    account_type = "checking"

    def matches(self, header: list[str]) -> bool:
        """True for exactly the ING betaalrekening header."""
        return header == COLUMNS

    def parse_row(self, row: dict[str, str]) -> NormalizedTransaction:
        """Convert one ING betaalrekening row."""
        name = clean_text(row["Naam / Omschrijving"])
        notes = clean_text(row["Mededelingen"])
        return NormalizedTransaction(
            account_number=require_account_number(row["Rekening"]),
            account_name=None,
            booking_date=parse_date(row["Datum"]),
            amount_cents=parse_signed_amount(row["Af Bij"], row["Bedrag (EUR)"]),
            currency=CURRENCY,
            counterparty_name=name,
            counterparty_account=counterparty_account(row["Tegenrekening"], notes),
            description=name,
            notes=notes,
            transaction_code=clean_text(row["Code"]),
            transaction_type=clean_text(row["Mutatiesoort"]),
            balance_after_cents=parse_optional_amount(row["Saldo na mutatie"]),
            bank_tag=clean_text(row["Tag"]),
            raw=dict(row),
        )

    def finish(
        self, rows: list[NumberedTransaction]
    ) -> tuple[list[NumberedTransaction], list[RowError]]:
        """Every line stands on its own."""
        return unchanged(rows)


def require_account_number(value: str) -> str:
    """The own account number, which must be present."""
    account_number = normalize_account_number(value)
    if account_number is None:
        raise ValueError("Kolom 'Rekening' is leeg.")
    return account_number


def counterparty_account(column_value: str, notes: str | None) -> str | None:
    """The counterparty column, or else the savings account number found in the notes."""
    from_column = normalize_account_number(column_value)
    if from_column is not None or notes is None:
        return from_column
    match = _SAVINGS_TRANSFER.search(notes)
    return normalize_account_number(match["number"]) if match else None
