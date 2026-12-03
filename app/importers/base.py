"""The bank independent transaction format and the protocol every importer follows."""

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol


@dataclass(frozen=True)
class NormalizedTransaction:
    """One transaction in a bank independent format. Amounts are signed integer cents."""

    account_number: str
    account_name: str | None
    booking_date: date
    amount_cents: int
    currency: str
    counterparty_name: str | None
    counterparty_account: str | None
    description: str | None
    notes: str | None
    transaction_code: str | None
    transaction_type: str | None
    balance_after_cents: int | None
    bank_tag: str | None
    raw: dict[str, str] = field(default_factory=dict)


class Importer(Protocol):
    """Converts the rows of one specific export format."""

    name: str
    display_name: str
    institution: str
    account_type: str

    def matches(self, header: list[str]) -> bool:
        """True if this importer understands a file with this header."""
        ...

    def parse_row(self, row: dict[str, str]) -> NormalizedTransaction:
        """Convert one CSV row. Raises ValueError with a Dutch message if it is invalid."""
        ...
