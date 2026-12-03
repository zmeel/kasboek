"""Tests for parsing and formatting amounts."""

import pytest

from app.money import format_amount, parse_amount


@pytest.mark.parametrize(
    ("text", "expected_cents"),
    [
        ("23,45", 2345),
        ("1234,56", 123456),
        ("1.234,56", 123456),
        ("1.234.567,89", 123456789),
        ("-12,00", -1200),
        ("+5,10", 510),
        ("0,5", 50),
        ("0,05", 5),
        ("12", 1200),
        ("  7,99 ", 799),
        ("-0,00", 0),
    ],
)
def test_parse_amount_accepts_dutch_notation(text: str, expected_cents: int) -> None:
    assert parse_amount(text) == expected_cents


@pytest.mark.parametrize(
    "text",
    ["", "abc", "12,345", "1,2,3", "12.34", "1.23,45", "€ 12,00", "12,", ",50", "1e3"],
)
def test_parse_amount_rejects_invalid_input(text: str) -> None:
    with pytest.raises(ValueError, match="Invalid amount"):
        parse_amount(text)


def test_parse_amount_returns_int_not_float() -> None:
    assert type(parse_amount("0,10")) is int


@pytest.mark.parametrize(
    ("cents", "expected_text"),
    [
        (0, "€ 0,00"),
        (5, "€ 0,05"),
        (2345, "€ 23,45"),
        (123456, "€ 1.234,56"),
        (123456789, "€ 1.234.567,89"),
        (-2345, "-€ 23,45"),
    ],
)
def test_format_amount_uses_dutch_notation(cents: int, expected_text: str) -> None:
    assert format_amount(cents) == expected_text


@pytest.mark.parametrize("cents", [0, 1, -1, 99, 100, 123456, -987654])
def test_format_and_parse_round_trip(cents: int) -> None:
    assert parse_amount(format_amount(cents).replace("€ ", "")) == cents
