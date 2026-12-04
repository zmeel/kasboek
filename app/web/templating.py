"""Shared Jinja2 template setup, including Dutch formatting filters."""

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.money import format_amount, group_thousands

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
VERSION_LENGTH = 10
DUTCH_DATE_FORMAT = "%d-%m-%Y"
WEEKDAY_ABBREVIATIONS = ("ma", "di", "wo", "do", "vr", "za", "zo")  # ISO order
MONTH_ABBREVIATIONS = (
    "jan",
    "feb",
    "mrt",
    "apr",
    "mei",
    "jun",
    "jul",
    "aug",
    "sep",
    "okt",
    "nov",
    "dec",
)

# ISO weekday number (as text, like the URL parameter) -> Dutch name.
WEEKDAY_NAMES = {
    "1": "maandag",
    "2": "dinsdag",
    "3": "woensdag",
    "4": "donderdag",
    "5": "vrijdag",
    "6": "zaterdag",
    "7": "zondag",
}


def format_date(value: date) -> str:
    """Format a date in Dutch notation, for example 31-01-2026."""
    return value.strftime(DUTCH_DATE_FORMAT)


def format_month(value: date) -> str:
    """Short Dutch month and year, for example "jan 2026"."""
    return f"{MONTH_ABBREVIATIONS[value.month - 1]} {value.year}"


def format_count(value: int) -> str:
    """A whole number grouped per thousand, for example "17.743"."""
    return group_thousands(value)


def format_decimal(value: Decimal) -> str:
    """A number with one decimal and a Dutch comma, for example "12,5"."""
    return f"{value:.1f}".replace(".", ",")


def format_percent(value: Decimal) -> str:
    """A percentage with one decimal, for example "12,5%"."""
    return f"{format_decimal(value)}%"


def create_templates() -> Jinja2Templates:
    """Templates with the money, number and date filters registered."""
    templates = Jinja2Templates(directory=TEMPLATES_DIR)
    templates.env.filters["euro"] = format_amount
    templates.env.filters["dutch_date"] = format_date
    templates.env.filters["month"] = format_month
    templates.env.filters["thousands"] = format_count
    templates.env.filters["decimal"] = format_decimal
    templates.env.filters["percent"] = format_percent
    templates.env.globals["weekday_names"] = WEEKDAY_NAMES
    templates.env.globals["asset_version"] = asset_version()
    return templates


def asset_version() -> str:
    """Short hash of the CSS and JavaScript files, appended to their URLs ("?v=...").

    It changes with every change to those files, so browsers load the new version instead
    of an old copy from their cache.
    """
    digest = hashlib.sha256()
    for path in sorted(STATIC_DIR.glob("*.[cj]s")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:VERSION_LENGTH]


templates = create_templates()
