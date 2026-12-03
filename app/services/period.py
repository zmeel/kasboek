"""Reporting periods for the dashboard: presets, a custom range and the period before."""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

MONTHS_PER_YEAR = 12


class PeriodChoice(StrEnum):
    """The periods the user can pick; the values are the URL parameter values."""

    THIS_MONTH = "deze_maand"
    LAST_MONTH = "vorige_maand"
    THIS_YEAR = "dit_jaar"
    LAST_YEAR = "vorig_jaar"
    LAST_12_MONTHS = "laatste_12_maanden"
    CUSTOM = "eigen"


PERIOD_NAMES = {
    PeriodChoice.THIS_MONTH: "Deze maand",
    PeriodChoice.LAST_MONTH: "Vorige maand",
    PeriodChoice.THIS_YEAR: "Dit jaar",
    PeriodChoice.LAST_YEAR: "Vorig jaar",
    PeriodChoice.LAST_12_MONTHS: "Laatste 12 maanden",
    PeriodChoice.CUSTOM: "Eigen periode",
}
DEFAULT_CHOICE = PeriodChoice.LAST_12_MONTHS


@dataclass(frozen=True)
class Period:
    """A range of days, both ends included.

    Presets move back in whole months to find the previous period (so "this month
    until the 3rd" compares with "last month until the 3rd"); a custom range moves
    back by its own number of days.
    """

    choice: PeriodChoice
    start: date
    end: date
    months_back: int | None = None

    def previous(self) -> "Period":
        """The period of the same length just before this one."""
        if self.months_back is None:
            length = self.end - self.start + timedelta(days=1)
            return Period(self.choice, self.start - length, self.end - length)
        months = -self.months_back
        start, end = shift_months(self.start, months), shift_months(self.end, months)
        return Period(self.choice, start, end, self.months_back)

    @property
    def months(self) -> list[date]:
        """The first day of every month the period touches."""
        months = []
        month = self.start.replace(day=1)
        while month <= self.end:
            months.append(month)
            month = shift_months(month, 1)
        return months


def choose_period(
    choice_text: str, start_text: str, end_text: str, today: date
) -> tuple[Period, str | None]:
    """The period asked for in the URL; on bad input the default plus a Dutch message."""
    choice = parse_choice(choice_text)
    if choice != PeriodChoice.CUSTOM:
        return preset_period(choice, today), None
    try:
        return custom_period(start_text, end_text), None
    except ValueError as error:
        return preset_period(DEFAULT_CHOICE, today), str(error)


def parse_choice(text: str) -> PeriodChoice:
    """The chosen preset, or the default for an empty or unknown value."""
    try:
        return PeriodChoice(text)
    except ValueError:
        return DEFAULT_CHOICE


def preset_period(choice: PeriodChoice, today: date) -> Period:
    """One of the fixed periods, relative to today."""
    first_of_month = today.replace(day=1)
    last_month = shift_months(first_of_month, -1)
    year = today.year
    presets = {
        PeriodChoice.THIS_MONTH: (first_of_month, today, 1),
        PeriodChoice.LAST_MONTH: (last_month, end_of_month(last_month), 1),
        PeriodChoice.THIS_YEAR: (date(year, 1, 1), today, MONTHS_PER_YEAR),
        PeriodChoice.LAST_YEAR: (date(year - 1, 1, 1), date(year - 1, 12, 31), MONTHS_PER_YEAR),
        PeriodChoice.LAST_12_MONTHS: (shift_months(first_of_month, -11), today, MONTHS_PER_YEAR),
    }
    start, end, months_back = presets[choice]
    return Period(choice, start, end, months_back)


def custom_period(start_text: str, end_text: str) -> Period:
    """A range chosen by the user. Raises ValueError (Dutch message) if unusable."""
    if not start_text or not end_text:
        raise ValueError("Kies voor een eigen periode zowel een begin- als een einddatum.")
    try:
        start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
    except ValueError as error:
        raise ValueError("De gekozen datum is ongeldig.") from error
    return Period(PeriodChoice.CUSTOM, min(start, end), max(start, end))


def shift_months(day: date, months: int) -> date:
    """The same day some months later (or earlier); month ends stay month ends."""
    month_index = day.year * MONTHS_PER_YEAR + day.month - 1 + months
    year, month = divmod(month_index, MONTHS_PER_YEAR)
    last_day = calendar.monthrange(year, month + 1)[1]
    is_month_end = day == end_of_month(day)
    return date(year, month + 1, last_day if is_month_end else min(day.day, last_day))


def end_of_month(day: date) -> date:
    """The last day of the month of the given day."""
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])
