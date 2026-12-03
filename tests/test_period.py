"""Tests for reporting periods: presets, custom ranges and the previous period."""

from datetime import date

import pytest

from app.services.period import (
    Period,
    PeriodChoice,
    choose_period,
    custom_period,
    preset_period,
    shift_months,
)

TODAY = date(2026, 12, 3)


@pytest.mark.parametrize(
    ("choice", "start", "end"),
    [
        (PeriodChoice.THIS_MONTH, date(2026, 12, 1), TODAY),
        (PeriodChoice.LAST_MONTH, date(2026, 11, 1), date(2026, 11, 30)),
        (PeriodChoice.THIS_YEAR, date(2026, 1, 1), TODAY),
        (PeriodChoice.LAST_YEAR, date(2025, 1, 1), date(2025, 12, 31)),
        (PeriodChoice.LAST_12_MONTHS, date(2026, 1, 1), TODAY),
    ],
)
def test_presets(choice: PeriodChoice, start: date, end: date) -> None:
    period = preset_period(choice, TODAY)
    assert (period.start, period.end) == (start, end)


def test_this_month_so_far_compares_with_the_same_days_last_month() -> None:
    previous = preset_period(PeriodChoice.THIS_MONTH, TODAY).previous()
    assert (previous.start, previous.end) == (date(2026, 11, 1), date(2026, 11, 3))


def test_previous_month_keeps_whole_months() -> None:
    previous = preset_period(PeriodChoice.LAST_MONTH, TODAY).previous()
    assert (previous.start, previous.end) == (date(2026, 10, 1), date(2026, 10, 31))


def test_previous_of_a_custom_range_has_the_same_number_of_days() -> None:
    previous = Period(PeriodChoice.CUSTOM, date(2026, 3, 11), date(2026, 3, 20)).previous()
    assert (previous.start, previous.end) == (date(2026, 3, 1), date(2026, 3, 10))


def test_months_lists_every_month_touched() -> None:
    period = Period(PeriodChoice.CUSTOM, date(2025, 11, 15), date(2026, 2, 1))
    assert period.months == [
        date(2025, 11, 1),
        date(2025, 12, 1),
        date(2026, 1, 1),
        date(2026, 2, 1),
    ]


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        (date(2026, 3, 31), -1, date(2026, 2, 28)),
        (date(2026, 2, 28), 1, date(2026, 3, 31)),
        (date(2026, 1, 15), -1, date(2025, 12, 15)),
        (date(2024, 2, 29), -12, date(2023, 2, 28)),
    ],
)
def test_shift_months(day: date, months: int, expected: date) -> None:
    assert shift_months(day, months) == expected


def test_custom_range_is_put_in_order() -> None:
    period = custom_period("2026-05-31", "2026-05-01")
    assert (period.start, period.end) == (date(2026, 5, 1), date(2026, 5, 31))


def test_unknown_choice_falls_back_to_last_12_months() -> None:
    period, error = choose_period("onzin", "", "", TODAY)
    assert period.choice == PeriodChoice.LAST_12_MONTHS
    assert error is None


@pytest.mark.parametrize(("start", "end"), [("", "2026-01-31"), ("2026-13-01", "2026-12-31")])
def test_unusable_custom_range_gives_a_message_and_the_default(start: str, end: str) -> None:
    period, error = choose_period("eigen", start, end, TODAY)
    assert period.choice == PeriodChoice.LAST_12_MONTHS
    assert error
