"""Money helpers: amounts are always integer cents, never floats."""

import re
from decimal import Decimal

CENTS_PER_EURO = 100

# Dutch notation: optional sign, euros with optional "." thousands separators,
# optional "," followed by one or two decimals. Examples: "23,45", "1.234,56", "-12".
_DUTCH_AMOUNT = re.compile(
    r"(?P<sign>[+-]?)"
    r"(?P<euros>\d{1,3}(?:\.\d{3})+|\d+)"
    r"(?:,(?P<decimals>\d{1,2}))?"
)


def parse_amount(text: str) -> int:
    """Parse a Dutch formatted amount such as "1.234,56" into integer cents."""
    match = _DUTCH_AMOUNT.fullmatch(text.strip())
    if match is None:
        raise ValueError(f"Invalid amount: {text!r}")
    euros = match["euros"].replace(".", "")
    decimals = match["decimals"] or "0"
    amount = Decimal(f"{match['sign']}{euros}.{decimals}")
    return int(amount * CENTS_PER_EURO)


def format_amount(cents: int) -> str:
    """Format integer cents in Dutch notation, for example "€ 1.234,56" or "-€ 23,45"."""
    sign = "-" if cents < 0 else ""
    euros, remainder = divmod(abs(cents), CENTS_PER_EURO)
    return f"{sign}€ {group_thousands(euros)},{remainder:02d}"


def group_thousands(number: int) -> str:
    """Group a whole number per thousand with dots, for example 1234567 -> "1.234.567"."""
    return f"{number:,}".replace(",", ".")


def format_plain_amount(cents: int) -> str:
    """Amount with a decimal comma and no thousands separator, for example "-1234,56".

    This is how amount fields and spreadsheets expect it; parse_amount reads it back.
    """
    sign = "-" if cents < 0 else ""
    euros, remainder = divmod(abs(cents), CENTS_PER_EURO)
    return f"{sign}{euros},{remainder:02d}"
