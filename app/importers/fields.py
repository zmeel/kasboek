"""Shared helpers to normalise CSV field values. Error messages are shown to the user."""

import re
from datetime import date, datetime

from app.money import parse_amount

DATE_FORMATS = ("%Y%m%d", "%Y-%m-%d", "%d-%m-%Y")
DEBIT = "af"
CREDIT = "bij"

_NOT_ALPHANUMERIC = re.compile(r"[^0-9A-Za-z]")
_WHITESPACE_RUN = re.compile(r"\s+")


def normalize_account_number(value: str) -> str | None:
    """Keep only letters and digits, uppercased: "D 123-4567" -> "D1234567"."""
    normalized = _NOT_ALPHANUMERIC.sub("", value).upper()
    return normalized or None


def clean_text(value: str) -> str | None:
    """Trim the text and collapse runs of whitespace into one space; empty becomes None."""
    cleaned = _WHITESPACE_RUN.sub(" ", value).strip()
    return cleaned or None


def parse_date(value: str) -> date:
    """Parse YYYYMMDD, YYYY-MM-DD or DD-MM-YYYY."""
    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), date_format).date()
        except ValueError:
            continue
    raise ValueError(f"Ongeldige datum: {value!r}.")


def parse_signed_amount(debit_or_credit: str, amount: str) -> int:
    """Combine an "Af"/"Bij" column with an unsigned amount into signed cents."""
    cents = parse_unsigned_amount(amount)
    direction = debit_or_credit.strip().lower()
    if direction == DEBIT:
        return -cents
    if direction == CREDIT:
        return cents
    raise ValueError(f"Onbekende waarde in 'Af Bij': {debit_or_credit!r}.")


def parse_unsigned_amount(value: str) -> int:
    """Parse an amount that must not carry a sign."""
    cents = parse_optional_amount(value)
    if cents is None or cents < 0 or value.strip().startswith(("+", "-")):
        raise ValueError(f"Ongeldig bedrag: {value!r}.")
    return cents


def parse_optional_amount(value: str) -> int | None:
    """Parse an amount in Dutch notation; an empty value becomes None."""
    if not value.strip():
        return None
    try:
        return parse_amount(value)
    except ValueError as error:
        raise ValueError(f"Ongeldig bedrag: {value!r}.") from error
