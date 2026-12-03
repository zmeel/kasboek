"""Convert DEGIRO bookings in foreign currencies to euro.

DEGIRO keeps a foreign balance (for example a US dividend in USD) until it exchanges it.
The exchange is two rows at the same moment: "Valuta Debitering" in the foreign currency
(with the rate in the FX column) and "Valuta Creditering" in euro (or the reverse when
buying abroad). Every foreign booking since the previous exchange in that currency is
converted with the actual rate of that exchange: euro amount / foreign amount.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby

from app.importers.base import NormalizedTransaction, NumberedTransaction, RowError
from app.money import format_plain_amount

EURO = "EUR"
EXCHANGE_TYPE = "Valutawissel"
NOT_CONVERTED = (
    "Bedrag in {currency} is nog niet omgerekend naar euro. Importeer later een "
    "overzicht waarin DEGIRO dit bedrag heeft omgewisseld."
)


@dataclass(frozen=True)
class Exchange:
    """The foreign and the euro row of one currency exchange."""

    foreign: NumberedTransaction
    euro: NumberedTransaction


def convert_to_euro(
    rows: list[NumberedTransaction],
) -> tuple[list[NumberedTransaction], list[RowError]]:
    """All rows in euro, in file order; foreign rows without a later exchange are errors."""
    converted: dict[int, NormalizedTransaction] = {}
    pending: dict[str, list[NumberedTransaction]] = defaultdict(list)
    for moment in moments(rows):
        for row in moment:
            if is_foreign(row) and not is_exchange(row):
                pending[row.transaction.currency].append(row)
        for exchange in exchanges(moment):
            waiting = pending.pop(exchange.foreign.transaction.currency, [])
            converted.update(convert_exchange(waiting, exchange))
    return assemble(rows, converted)


def moments(rows: list[NumberedTransaction]) -> list[list[NumberedTransaction]]:
    """Rows grouped by date and time, oldest first (the file lists the newest first)."""
    chronological = sorted(reversed(rows), key=moment_key)
    return [list(group) for _, group in groupby(chronological, key=moment_key)]


def moment_key(row: NumberedTransaction) -> tuple[str, str]:
    """Date and time of a row, sortable."""
    raw = row.transaction.raw
    return row.transaction.booking_date.isoformat(), raw.get("Tijd") or raw.get("Time", "")


def is_foreign(row: NumberedTransaction) -> bool:
    """True for a row in another currency than euro."""
    return row.transaction.currency != EURO


def is_exchange(row: NumberedTransaction) -> bool:
    """True for one half of a currency exchange."""
    return row.transaction.transaction_type == EXCHANGE_TYPE


def exchanges(moment: list[NumberedTransaction]) -> list[Exchange]:
    """Pair each foreign exchange row with the nearest euro exchange row of the moment."""
    euro_rows = [row for row in moment if is_exchange(row) and not is_foreign(row)]
    pairs: list[Exchange] = []
    for foreign in (row for row in moment if is_exchange(row) and is_foreign(row)):
        if not euro_rows:
            break
        partner = min(euro_rows, key=lambda row: abs(row.line_number - foreign.line_number))
        euro_rows.remove(partner)
        pairs.append(Exchange(foreign, partner))
    return pairs


def convert_exchange(
    waiting: list[NumberedTransaction], exchange: Exchange
) -> dict[int, NormalizedTransaction]:
    """The waiting foreign rows and the foreign exchange row, converted to euro."""
    euro_total = exchange.euro.transaction.amount_cents
    foreign_total = -exchange.foreign.transaction.amount_cents
    if foreign_total == 0:
        return {}
    rate = exchange.foreign.transaction.raw.get("FX", "")
    amounts = euro_amounts(
        [row.transaction.amount_cents for row in waiting], euro_total, foreign_total
    )
    result = {
        row.line_number: in_euro(row.transaction, amount, rate)
        for row, amount in zip(waiting, amounts, strict=True)
    }
    result[exchange.foreign.line_number] = in_euro(exchange.foreign.transaction, -euro_total, rate)
    return result


def euro_amounts(foreign_amounts: list[int], euro_total: int, foreign_total: int) -> list[int]:
    """Each amount times euro_total / foreign_total, rounded to whole cents.

    When the amounts together are exactly what was exchanged, the rounding difference goes
    to the largest amount, so the euro amounts add up to exactly the exchanged euros.
    """
    amounts = [scaled(amount, euro_total, foreign_total) for amount in foreign_amounts]
    if foreign_amounts and sum(foreign_amounts) == foreign_total:
        largest = max(range(len(amounts)), key=lambda index: abs(foreign_amounts[index]))
        amounts[largest] += euro_total - sum(amounts)
    return amounts


def scaled(amount: int, numerator: int, denominator: int) -> int:
    """amount * numerator / denominator, rounded half away from zero."""
    exact = Decimal(amount) * Decimal(numerator) / Decimal(denominator)
    return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def in_euro(transaction: NormalizedTransaction, amount: int, rate: str) -> NormalizedTransaction:
    """The transaction in euro; the notes keep the original amount and the rate."""
    original = (
        f"Oorspronkelijk {transaction.currency} {format_plain_amount(transaction.amount_cents)}"
    )
    if rate:
        original += f", koers {rate}"
    notes = f"{transaction.notes}; {original}" if transaction.notes else original
    return replace(
        transaction, amount_cents=amount, currency=EURO, notes=notes, balance_after_cents=None
    )


def assemble(
    rows: list[NumberedTransaction], converted: dict[int, NormalizedTransaction]
) -> tuple[list[NumberedTransaction], list[RowError]]:
    """Euro rows unchanged, converted rows replaced, other foreign rows as errors."""
    kept: list[NumberedTransaction] = []
    errors: list[RowError] = []
    for row in rows:
        if not is_foreign(row):
            kept.append(row)
        elif row.line_number in converted:
            kept.append(NumberedTransaction(row.line_number, converted[row.line_number]))
        else:
            message = NOT_CONVERTED.format(currency=row.transaction.currency)
            errors.append(RowError(row.line_number, message))
    return kept, errors
