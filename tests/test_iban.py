"""Tests for IBAN helpers."""

import pytest

from app.iban import bank_name, has_valid_checksum, looks_like_iban
from tests.factories import dutch_iban


def test_known_valid_iban() -> None:
    assert has_valid_checksum("NL91ABNA0417164300")


def test_wrong_check_digits_are_detected() -> None:
    assert not has_valid_checksum("NL92ABNA0417164300")


def test_generated_test_iban_is_valid() -> None:
    assert has_valid_checksum(dutch_iban("NNBA", "0123456789"))


@pytest.mark.parametrize(
    ("number", "expected"),
    [("NL91ABNA0417164300", True), ("D1234567", False), ("NL00TEST", False)],
)
def test_looks_like_iban(number: str, expected: bool) -> None:
    assert looks_like_iban(number) is expected


def test_bank_name() -> None:
    assert bank_name(dutch_iban("NNBA", "0123456789")) == "Nationale-Nederlanden"
    assert bank_name("NL91ABNA0417164300") == "ABN AMRO"
    assert bank_name("D1234567") is None
