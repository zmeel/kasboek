"""Tests for transaction fingerprints."""

from dataclasses import replace
from datetime import date

from app.importers.base import NormalizedTransaction
from app.importers.fingerprint import fingerprints

COFFEE = NormalizedTransaction(
    account_number="NL00TEST0000000001",
    account_name=None,
    booking_date=date(2026, 1, 10),
    amount_cents=-250,
    currency="EUR",
    counterparty_name="Koffiebar",
    counterparty_account=None,
    description="Koffiebar",
    notes=None,
    transaction_code="BA",
    transaction_type="Betaalautomaat",
    balance_after_cents=None,
    bank_tag=None,
)


def test_identical_transactions_in_one_file_get_different_fingerprints() -> None:
    first, second = fingerprints([COFFEE, COFFEE])
    assert first != second


def test_fingerprints_are_stable_between_files() -> None:
    assert fingerprints([COFFEE, COFFEE]) == fingerprints([COFFEE, COFFEE])


def test_bank_tag_and_derived_counterparty_do_not_change_the_fingerprint() -> None:
    changed = replace(COFFEE, bank_tag="koffie", counterparty_account="D1234567")
    assert fingerprints([COFFEE]) == fingerprints([changed])


def test_amount_changes_the_fingerprint() -> None:
    assert fingerprints([COFFEE]) != fingerprints([replace(COFFEE, amount_cents=-251)])
