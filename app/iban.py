"""IBAN helpers: checksum validation and the bank behind a Dutch IBAN."""

import re

# Looks like an IBAN: country code, two check digits, then the account part.
_IBAN_SHAPE = re.compile(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}")
IBAN_MODULUS = 97
DUTCH_BANK_CODE = slice(4, 8)

DUTCH_BANKS = {
    "ABNA": "ABN AMRO",
    "ASNB": "ASN Bank",
    "BUNQ": "bunq",
    "INGB": "ING",
    "KNAB": "Knab",
    "NNBA": "Nationale-Nederlanden",
    "RABO": "Rabobank",
    "RBRB": "RegioBank",
    "SNSB": "SNS",
    "TRIO": "Triodos Bank",
}


def looks_like_iban(account_number: str) -> bool:
    """True for a normalised number shaped like an IBAN (not e.g. "D1234567")."""
    return _IBAN_SHAPE.fullmatch(account_number) is not None


def has_valid_checksum(iban: str) -> bool:
    """Check the two check digits (ISO 7064 mod 97-10) of a normalised IBAN."""
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(int(character, 36)) for character in rearranged)
    return int(digits) % IBAN_MODULUS == 1


def bank_name(account_number: str) -> str | None:
    """Name of the Dutch bank of an IBAN, or None if unknown."""
    if not account_number.startswith("NL") or not looks_like_iban(account_number):
        return None
    return DUTCH_BANKS.get(account_number[DUTCH_BANK_CODE])
