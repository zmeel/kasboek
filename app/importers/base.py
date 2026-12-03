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
    # True when the bank file itself shows this is no income or expense, such as buying
    # shares or a deposit at an investment account (see TRADE_TYPES).
    is_internal_transfer: bool = False


# Transaction types of buying and selling investments: money becomes shares (or back).
# They are internal, and the wealth overview counts them as value of the investments.
BUY_TYPE = "Aankoop effecten"
SELL_TYPE = "Verkoop effecten"
TRADE_TYPES = (BUY_TYPE, SELL_TYPE)


@dataclass(frozen=True)
class NumberedTransaction:
    """A parsed transaction and the line it came from."""

    line_number: int
    transaction: NormalizedTransaction


@dataclass(frozen=True)
class RowError:
    """A line that could not be read, with the reason (in Dutch)."""

    line_number: int
    message: str


class Importer(Protocol):
    """Converts the rows of one specific export format."""

    name: str
    display_name: str
    institution: str
    account_type: str

    def matches(self, header: list[str]) -> bool:
        """True if this importer understands a file with this header."""
        ...

    def parse_row(self, row: dict[str, str]) -> NormalizedTransaction | None:
        """Convert one CSV row, or None for a line that is no booking (it is skipped).

        Raises ValueError with a Dutch message if the line is invalid.
        """
        ...

    def finish(
        self, rows: list[NumberedTransaction]
    ) -> tuple[list[NumberedTransaction], list[RowError]]:
        """Work that needs the whole file (such as currency conversion), in file order.

        Returns the transactions to import and the lines that cannot be used.
        """
        ...


def unchanged(rows: list[NumberedTransaction]) -> tuple[list[NumberedTransaction], list[RowError]]:
    """finish() for importers that need nothing beyond single lines."""
    return rows, []
