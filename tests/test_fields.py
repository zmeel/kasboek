"""Tests for normalising field values."""

from datetime import date

import pytest

from app.importers.fields import (
    clean_text,
    normalize_account_number,
    parse_date,
    parse_signed_amount,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("NL08 INGB 0001 2345 67", "NL08INGB0001234567"),
        ("nl08ingb0001234567", "NL08INGB0001234567"),
        ("D 123-4567", "D1234567"),
        ("D1234567", "D1234567"),
        ("", None),
        (" - ", None),
    ],
)
def test_normalize_account_number(raw: str, expected: str | None) -> None:
    assert normalize_account_number(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Pin  Utrecht   Twijn", "Pin Utrecht Twijn"), ("  a\tb  ", "a b"), ("", None), ("  ", None)],
)
def test_clean_text(raw: str, expected: str | None) -> None:
    assert clean_text(raw) == expected


@pytest.mark.parametrize("raw", ["20251231", "2025-12-31", "31-12-2025"])
def test_parse_date_accepts_known_formats(raw: str) -> None:
    assert parse_date(raw) == date(2025, 12, 31)


@pytest.mark.parametrize("raw", ["", "2025/12/31", "20251332", "31-12-25"])
def test_parse_date_rejects_other_input(raw: str) -> None:
    with pytest.raises(ValueError, match="Ongeldige datum"):
        parse_date(raw)


@pytest.mark.parametrize(
    ("direction", "amount", "expected"),
    [("Af", "51,48", -5148), ("Bij", "1000,00", 100000), ("af", "1.234,56", -123456)],
)
def test_parse_signed_amount(direction: str, amount: str, expected: int) -> None:
    assert parse_signed_amount(direction, amount) == expected


@pytest.mark.parametrize(("direction", "amount"), [("Weg", "1,00"), ("Af", "-1,00"), ("Af", "")])
def test_parse_signed_amount_rejects_invalid_input(direction: str, amount: str) -> None:
    with pytest.raises(ValueError):
        parse_signed_amount(direction, amount)
