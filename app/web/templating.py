"""Shared Jinja2 template setup, including Dutch formatting filters."""

from datetime import date
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.money import format_amount

TEMPLATES_DIR = Path(__file__).parent / "templates"
DUTCH_DATE_FORMAT = "%d-%m-%Y"


def format_date(value: date) -> str:
    """Format a date in Dutch notation, for example 31-01-2026."""
    return value.strftime(DUTCH_DATE_FORMAT)


def create_templates() -> Jinja2Templates:
    """Templates with the money and date filters registered."""
    templates = Jinja2Templates(directory=TEMPLATES_DIR)
    templates.env.filters["euro"] = format_amount
    templates.env.filters["dutch_date"] = format_date
    return templates


templates = create_templates()
