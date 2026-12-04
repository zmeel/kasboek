"""Store a TransactionFilter as JSON (for label rules) and read it back.

Only fields that differ from their default are written, with lists sorted, so the same
search always gives the same text. Unknown keys are ignored when reading, so an older
rule keeps working after a filter field is removed. A renamed field is read under its
new name (RENAMED_FIELDS).
"""

import json
from dataclasses import fields
from datetime import date
from typing import Any

from app.db.queries import Direction, TransactionFilter

DATE_FIELDS = {"date_from", "date_to"}
DIRECTION_FIELD = "direction"
DEFAULTS = {field.name: field.default for field in fields(TransactionFilter)}
# "All of these labels" became "one of these labels": a transaction has only one label now.
RENAMED_FIELDS = {"labels_all": "labels_any"}


def filter_to_json(search: TransactionFilter) -> str:
    """Canonical JSON text of the filter."""
    data = {
        name: json_value(getattr(search, name))
        for name, default in DEFAULTS.items()
        if getattr(search, name) != default
    }
    return json.dumps(data, sort_keys=True, ensure_ascii=False)


def json_value(value: Any) -> Any:
    """A filter value as plain JSON data."""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, tuple):
        return sorted(value)
    return value


def filter_from_json(text: str) -> TransactionFilter:
    """The filter described by the JSON text."""
    data: dict[str, Any] = json.loads(text)
    renamed = {RENAMED_FIELDS.get(name, name): value for name, value in data.items()}
    known = {name: python_value(name, value) for name, value in renamed.items() if name in DEFAULTS}
    return TransactionFilter(**known)


def python_value(name: str, value: Any) -> Any:
    """A JSON value converted back to the type of the filter field."""
    if name in DATE_FIELDS:
        return date.fromisoformat(value)
    if name == DIRECTION_FIELD:
        return Direction(value)
    if isinstance(DEFAULTS[name], tuple):
        return tuple(value)
    return value
