"""Translate URL/form parameters (Dutch names) into a TransactionFilter."""

from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlencode

from starlette.datastructures import ImmutableMultiDict

from app.db.queries import DAYS_PER_WEEK, Direction, TransactionFilter
from app.money import parse_amount

TEXT = "q"
DATE_FROM = "van"
DATE_TO = "tot"
AMOUNT_MIN = "min"
AMOUNT_MAX = "max"
DIRECTION = "richting"
ACCOUNT = "rekening"
LABEL = "label"
LABEL_MODE = "labelmodus"
LABEL_MODE_ALL = "alle"
WITHOUT_LABEL = "niet_label"
UNLABELED = "zonder_label"
TRANSACTION_TYPE = "soort"
HIDE_TRANSFERS = "zonder_overboekingen"
COUNTERPARTY = "tegenpartij"
WEEKDAY = "weekdag"
PAGE = "pagina"
SORT = "sorteer"

# Parameters that describe the view or a message, not the search itself.
NON_FILTER_PARAMS = {PAGE, SORT, "bulk", "aantal", "label_id", "fout"}


# Query parameters and form data both are a MultiDict (a key can occur more than once).
MultiValues = ImmutableMultiDict[str, Any]


@dataclass(frozen=True)
class ParsedFilter:
    """The filter plus messages about input that could not be used."""

    search: TransactionFilter
    errors: list[str]


def filter_from_params(params: MultiValues) -> ParsedFilter:
    """Build the filter; invalid dates or amounts are ignored and reported."""
    errors: list[str] = []
    search = TransactionFilter(**value_fields(params, errors), **choice_fields(params))
    return ParsedFilter(search, errors)


def value_fields(params: MultiValues, errors: list[str]) -> dict[str, Any]:
    """Free text, period and amount range."""
    return {
        "text": text_value(params, TEXT),
        "date_from": date_value(params, DATE_FROM, errors),
        "date_to": date_value(params, DATE_TO, errors),
        "amount_min_cents": amount_value(params, AMOUNT_MIN, errors),
        "amount_max_cents": amount_value(params, AMOUNT_MAX, errors),
    }


def choice_fields(params: MultiValues) -> dict[str, Any]:
    """Direction, accounts, labels, types and switches."""
    labels = int_values(params, LABEL)
    match_all = text_value(params, LABEL_MODE) == LABEL_MODE_ALL
    return {
        "direction": direction_value(params),
        "account_ids": int_values(params, ACCOUNT),
        "labels_any": () if match_all else labels,
        "labels_all": labels if match_all else (),
        "labels_none": int_values(params, WITHOUT_LABEL),
        "unlabeled": bool(text_value(params, UNLABELED)),
        "transaction_types": tuple(
            str(value) for value in params.getlist(TRANSACTION_TYPE) if value
        ),
        "include_transfers": not text_value(params, HIDE_TRANSFERS),
        "counterparty": text_value(params, COUNTERPARTY),
        "weekdays": tuple(day for day in int_values(params, WEEKDAY) if 1 <= day <= DAYS_PER_WEEK),
    }


def text_value(params: MultiValues, key: str) -> str | None:
    """Trimmed text, or None when empty."""
    value = str(params.get(key) or "").strip()
    return value or None


def date_value(params: MultiValues, key: str, errors: list[str]) -> date | None:
    """ISO date (from an <input type=date>), or None."""
    value = text_value(params, key)
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        errors.append(f"Ongeldige datum: {value}")
        return None


def amount_value(params: MultiValues, key: str, errors: list[str]) -> int | None:
    """Positive amount in cents from Dutch notation ("12,50"), or None."""
    value = text_value(params, key)
    if value is None:
        return None
    try:
        return abs(parse_amount(value))
    except ValueError:
        errors.append(f"Ongeldig bedrag: {value}")
        return None


def direction_value(params: MultiValues) -> Direction | None:
    """ "in" or "uit", or None for both."""
    value = text_value(params, DIRECTION)
    if value == "in":
        return Direction.IN
    if value == "uit":
        return Direction.OUT
    return None


def int_values(params: MultiValues, key: str) -> tuple[int, ...]:
    """All values of the key that are whole numbers."""
    return tuple(int(value) for value in params.getlist(key) if str(value).isdigit())


def int_value(params: MultiValues, key: str, default: int) -> int:
    """A single whole number, or the default."""
    value = str(params.get(key) or "")
    return int(value) if value.isdigit() else default


def filter_query(params: MultiValues) -> str:
    """The search part of the parameters as a query string (no page, sort or messages)."""
    pairs = [
        (key, str(value))
        for key, value in params.multi_items()
        if key not in NON_FILTER_PARAMS and str(value) != ""
    ]
    return urlencode(pairs)
