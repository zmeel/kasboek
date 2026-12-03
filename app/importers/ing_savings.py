"""ING spaarrekening (savings account) CSV export."""

from app.importers.base import NormalizedTransaction, NumberedTransaction, RowError, unchanged
from app.importers.fields import (
    clean_text,
    normalize_account_number,
    parse_date,
    parse_optional_amount,
    parse_signed_amount,
)
from app.importers.ing_checking import require_account_number

COLUMNS = [
    "Datum",
    "Omschrijving",
    "Rekening",
    "Rekening naam",
    "Tegenrekening",
    "Af Bij",
    "Bedrag",
    "Valuta",
    "Mutatiesoort",
    "Mededelingen",
    "Saldo na mutatie",
]
DEFAULT_CURRENCY = "EUR"


class IngSavingsImporter:
    """Importer for the ING spaarrekening export."""

    name = "ing_savings"
    display_name = "ING spaarrekening"
    institution = "ING"
    account_type = "savings"

    def matches(self, header: list[str]) -> bool:
        """True for exactly the ING spaarrekening header."""
        return header == COLUMNS

    def parse_row(self, row: dict[str, str]) -> NormalizedTransaction:
        """Convert one ING spaarrekening row."""
        return NormalizedTransaction(
            account_number=require_account_number(row["Rekening"]),
            account_name=clean_text(row["Rekening naam"]),
            booking_date=parse_date(row["Datum"]),
            amount_cents=parse_signed_amount(row["Af Bij"], row["Bedrag"]),
            currency=(clean_text(row["Valuta"]) or DEFAULT_CURRENCY).upper(),
            counterparty_name=None,
            counterparty_account=normalize_account_number(row["Tegenrekening"]),
            description=clean_text(row["Omschrijving"]),
            notes=clean_text(row["Mededelingen"]),
            transaction_code=None,
            transaction_type=clean_text(row["Mutatiesoort"]),
            balance_after_cents=parse_optional_amount(row["Saldo na mutatie"]),
            bank_tag=None,
            raw=dict(row),
        )

    def finish(
        self, rows: list[NumberedTransaction]
    ) -> tuple[list[NumberedTransaction], list[RowError]]:
        """Every line stands on its own."""
        return unchanged(rows)
