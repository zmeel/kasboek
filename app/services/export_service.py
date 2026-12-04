"""CSV export of the transactions matching a search, for Excel or another spreadsheet.

Dutch spreadsheet conventions: ";" between columns, dates as DD-MM-YYYY, amounts with a
decimal comma and no thousands separator, UTF-8 with a byte order mark so Excel reads
accents correctly. Text that a spreadsheet could run as a formula (starting with
= + - @, tab or carriage return) gets a leading apostrophe (CSV injection).
"""

import csv
import io
from collections.abc import Iterator
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ORIGIN_MANUAL, ORIGIN_MIRROR, Transaction
from app.db.queries import TransactionFilter, filter_conditions
from app.money import format_plain_amount
from app.services.search_service import eager_loads

DELIMITER = ";"
BYTE_ORDER_MARK = "\ufeff"
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
TAG_SEPARATOR = ", "
ORIGIN_NAMES = {ORIGIN_MIRROR: "spiegelboeking", ORIGIN_MANUAL: "met de hand"}
HEADER = [
    "Datum",
    "Rekening",
    "Rekeningnummer",
    "Tegenpartij",
    "Tegenrekening",
    "Omschrijving",
    "Mededelingen",
    "Mutatiesoort",
    "Bedrag",
    "Valuta",
    "Saldo na mutatie",
    "Label",
    "Tags",
    "Interne overboeking",
    "Herkomst",
]


def export_csv(session: Session, search: TransactionFilter) -> str:
    """The matching transactions as CSV text, oldest first."""
    buffer = io.StringIO()
    buffer.write(BYTE_ORDER_MARK)
    writer = csv.writer(buffer, delimiter=DELIMITER, lineterminator="\r\n")
    writer.writerow(HEADER)
    writer.writerows(export_rows(session, search))
    return buffer.getvalue()


def export_rows(session: Session, search: TransactionFilter) -> Iterator[list[str]]:
    """One row of cells per matching transaction."""
    query = (
        select(Transaction)
        .where(*filter_conditions(search))
        .order_by(Transaction.booking_date, Transaction.id)
        .options(*eager_loads())
    )
    for transaction in session.scalars(query):
        yield transaction_cells(transaction)


def transaction_cells(transaction: Transaction) -> list[str]:
    """The cells of one transaction, in the order of HEADER."""
    balance = transaction.balance_after_cents
    return [
        dutch_date(transaction.booking_date),
        *text_cells(transaction),
        format_plain_amount(transaction.amount_cents),
        transaction.currency,
        format_plain_amount(balance) if balance is not None else "",
        safe_text(transaction.label.path if transaction.label else None),
        safe_text(tag_names(transaction)),
        "ja" if transaction.is_internal_transfer else "nee",
        ORIGIN_NAMES.get(transaction.origin, ""),
    ]


def text_cells(transaction: Transaction) -> list[str]:
    """Account, counterparty and description columns, safe for spreadsheets."""
    texts = [
        transaction.account.display_name,
        transaction.account.account_number,
        transaction.counterparty_name,
        transaction.counterparty_account,
        transaction.description,
        transaction.notes,
        transaction.transaction_type,
    ]
    return [safe_text(text) for text in texts]


def tag_names(transaction: Transaction) -> str:
    """The tags of the transaction, alphabetically."""
    return TAG_SEPARATOR.join(tag.name for tag in transaction.tags)


def safe_text(text: str | None) -> str:
    """Text that a spreadsheet will show as text, never run as a formula."""
    if not text:
        return ""
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def dutch_date(day: date) -> str:
    """For example "31-01-2026"."""
    return day.strftime("%d-%m-%Y")
