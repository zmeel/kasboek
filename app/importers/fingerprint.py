"""Fingerprints identify a transaction, so overlapping exports are not imported twice.

Deliberately left out: bank_tag (can change later in the bank app) and
counterparty_account (sometimes derived from the notes; improving that derivation must
not turn existing transactions into "new" ones).
"""

import hashlib
from collections import Counter
from collections.abc import Iterable

from app.importers.base import NormalizedTransaction

FIELD_SEPARATOR = "\x1f"


def identity_key(transaction: NormalizedTransaction) -> str:
    """The fields that together identify a transaction, joined into one string."""
    values = (
        transaction.account_number,
        transaction.booking_date.isoformat(),
        transaction.amount_cents,
        transaction.currency,
        transaction.counterparty_name,
        transaction.description,
        transaction.notes,
        transaction.balance_after_cents,
    )
    return FIELD_SEPARATOR.join("" if value is None else str(value) for value in values)


def fingerprints(transactions: Iterable[NormalizedTransaction]) -> list[str]:
    """SHA-256 fingerprint per transaction; identical ones get an occurrence number."""
    seen: Counter[str] = Counter()
    result = []
    for transaction in transactions:
        key = identity_key(transaction)
        result.append(sha256_hex(f"{key}{FIELD_SEPARATOR}{seen[key]}"))
        seen[key] += 1
    return result


def sha256_hex(text: str) -> str:
    """Hex SHA-256 digest of the UTF-8 encoded text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
