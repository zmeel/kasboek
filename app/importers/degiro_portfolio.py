"""DEGIRO portefeuille (Portfolio.csv): the value of all positions on the day of the export.

The export has one row per product and a cash row (without symbol/ISIN). Only the total
value in euro is used: that is the valuation of the investments on that day.
"""

from dataclasses import dataclass

from app.importers.csv_reading import CsvContent, read_csv, to_record
from app.importers.fields import clean_text, parse_optional_amount

COLUMNS_START = [
    "Product",
    "Symbool/ISIN",
    "Aantal",
    "Slotkoers",
    "Lokale waarde",
    "",
    "Waarde in EUR",
]
ENGLISH_COLUMNS_START = [
    "Product",
    "Symbol/ISIN",
    "Quantity",
    "Closing",
    "Local value",
    "",
    "Value in EUR",
]
# Column positions of the symbol and the value in euro (the same in both languages).
SYMBOL_POSITION = 1
VALUE_POSITION = 6
NOT_A_PORTFOLIO = (
    "Dit is geen DEGIRO portefeuille-export. Download in DEGIRO bij Portefeuille de export als CSV."
)


@dataclass(frozen=True)
class PortfolioSnapshot:
    """Totals of a portfolio export, in cents."""

    positions_cents: int
    cash_cents: int | None
    position_count: int


def read_portfolio(content: bytes) -> PortfolioSnapshot:
    """Totals of a Portfolio.csv. Raises ValueError (Dutch message) for unusable files."""
    csv_content = read_csv(content)
    if csv_content.header[: len(COLUMNS_START)] not in (COLUMNS_START, ENGLISH_COLUMNS_START):
        raise ValueError(NOT_A_PORTFOLIO)
    positions: list[int] = []
    cash: list[int] = []
    for fields in records(csv_content):
        target = positions if clean_text(fields[SYMBOL_POSITION]) else cash
        target.append(parse_optional_amount(fields[VALUE_POSITION]) or 0)
    return PortfolioSnapshot(sum(positions), sum(cash) if cash else None, len(positions))


def records(csv_content: CsvContent) -> list[list[str]]:
    """The fields of every data row; a row with another column count is an error."""
    result: list[list[str]] = []
    for row in csv_content.rows:
        try:
            result.append(list(to_record(csv_content.header, row).values()))
        except ValueError as error:
            raise ValueError(f"Regel {row.line_number}: {error}") from error
    return result
