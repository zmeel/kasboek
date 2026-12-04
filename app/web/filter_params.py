"""Translate URL/form parameters (Dutch names) into a TransactionFilter."""

from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlencode

from starlette.datastructures import ImmutableMultiDict

from app.db.queries import DAYS_PER_WEEK, Direction, TransactionFilter
from app.importers.fields import normalize_account_number
from app.money import format_plain_amount, parse_amount

TEXT = "q"
DATE_FROM = "van"
DATE_TO = "tot"
AMOUNT_MIN = "min"
AMOUNT_MAX = "max"
DIRECTION = "richting"
ACCOUNT = "rekening"
LABEL = "label"
WITHOUT_LABEL = "niet_label"
UNLABELED = "zonder_label"
TAG = "tag"
TAG_MODE = "tagmodus"
TAG_MODE_ALL = "alle"
WITHOUT_TAG = "niet_tag"
TRANSACTION_TYPE = "soort"
HIDE_TRANSFERS = "zonder_overboekingen"
COUNTERPARTY = "tegenpartij"
COUNTERPARTY_ACCOUNT = "tegenrekening"
WEEKDAY = "weekdag"
PAGE = "pagina"
DIRECTION_NAMES = {Direction.IN: "in", Direction.OUT: "uit"}
SORT = "sorteer"

# Parameters that describe the view or a message, not the search itself.
NON_FILTER_PARAMS = {PAGE, SORT, "bulk", "aantal", "label_id", "fout", "regel", "vervolg"}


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
    search = TransactionFilter(
        **value_fields(params, errors), **label_fields(params), **choice_fields(params)
    )
    return ParsedFilter(search, errors)


def value_fields(params: MultiValues, errors: list[str]) -> dict[str, Any]:
    """Free text, counterparty account, period and amount range."""
    return {
        "text": text_value(params, TEXT),
        "counterparty_account": normalize_account_number(
            text_value(params, COUNTERPARTY_ACCOUNT) or ""
        ),
        "date_from": date_value(params, DATE_FROM, errors),
        "date_to": date_value(params, DATE_TO, errors),
        "amount_min_cents": amount_value(params, AMOUNT_MIN, errors),
        "amount_max_cents": amount_value(params, AMOUNT_MAX, errors),
    }


def label_fields(params: MultiValues) -> dict[str, Any]:
    """Labels (one of them, none of them, or no label) and tags (any or all, or none)."""
    tags = int_values(params, TAG)
    match_all = text_value(params, TAG_MODE) == TAG_MODE_ALL
    return {
        "labels_any": int_values(params, LABEL),
        "labels_none": int_values(params, WITHOUT_LABEL),
        "unlabeled": bool(text_value(params, UNLABELED)),
        "tags_any": () if match_all else tags,
        "tags_all": tags if match_all else (),
        "tags_none": int_values(params, WITHOUT_TAG),
    }


def choice_fields(params: MultiValues) -> dict[str, Any]:
    """Direction, accounts, types and switches."""
    return {
        "direction": direction_value(params),
        "account_ids": int_values(params, ACCOUNT),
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


def params_from_filter(search: TransactionFilter) -> list[tuple[str, str]]:
    """URL parameters that describe the filter (the reverse of filter_from_params).

    A selection of transaction ids has no URL form and is left out.
    """
    return [*value_pairs(search), *label_pairs(search), *choice_pairs(search)]


def value_pairs(search: TransactionFilter) -> list[tuple[str, str]]:
    """Free text, period and amount range."""
    values = {
        TEXT: search.text,
        DATE_FROM: search.date_from.isoformat() if search.date_from else None,
        DATE_TO: search.date_to.isoformat() if search.date_to else None,
        AMOUNT_MIN: plain_or_none(search.amount_min_cents),
        AMOUNT_MAX: plain_or_none(search.amount_max_cents),
        COUNTERPARTY: search.counterparty,
        COUNTERPARTY_ACCOUNT: search.counterparty_account,
    }
    return [(key, value) for key, value in values.items() if value is not None]


def plain_or_none(cents: int | None) -> str | None:
    """Amount as the amount fields expect it, or None."""
    return format_plain_amount(cents) if cents is not None else None


def label_pairs(search: TransactionFilter) -> list[tuple[str, str]]:
    """Label and tag choices; "all of these tags" needs the tag mode."""
    pairs = [(LABEL, str(label_id)) for label_id in search.labels_any]
    pairs += [(WITHOUT_LABEL, str(label_id)) for label_id in search.labels_none]
    if search.unlabeled:
        pairs.append((UNLABELED, "1"))
    pairs += [(TAG, str(tag_id)) for tag_id in (*search.tags_any, *search.tags_all)]
    if search.tags_all:
        pairs.append((TAG_MODE, TAG_MODE_ALL))
    pairs += [(WITHOUT_TAG, str(tag_id)) for tag_id in search.tags_none]
    return pairs


def choice_pairs(search: TransactionFilter) -> list[tuple[str, str]]:
    """Direction, accounts, types, weekdays and the transfer switch."""
    pairs = [(ACCOUNT, str(account_id)) for account_id in search.account_ids]
    if search.direction is not None:
        pairs.append((DIRECTION, DIRECTION_NAMES[search.direction]))
    pairs += [(TRANSACTION_TYPE, name) for name in search.transaction_types]
    pairs += [(WEEKDAY, str(day)) for day in search.weekdays]
    if not search.include_transfers:
        pairs.append((HIDE_TRANSFERS, "1"))
    return pairs
