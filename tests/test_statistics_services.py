"""Tests for the statistics services: labels, trends, patterns and counterparties."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.db.queries import TransactionFilter
from app.services.period import Period, PeriodChoice
from app.services.statistics.common import Measure, in_period, share, total_of
from app.services.statistics.counterparties import per_counterparty, recurring_payments
from app.services.statistics.labels import label_distribution, labels_per_month
from app.services.statistics.patterns import amount_histogram, per_weekday
from app.services.statistics.trends import monthly_trend, moving_average, year_comparison
from tests.factories import attach, make_label, make_transaction

QUARTER = Period(PeriodChoice.CUSTOM, date(2026, 1, 1), date(2026, 3, 31))
MONTHS = QUARTER.months
EVERYTHING = in_period(TransactionFilter(), QUARTER)
EXPENSES = Measure.EXPENSES


def spend(session: Session, day: date, cents: int, name: str = "Winkel", **fields: object) -> None:
    """An expense (cents > 0 means money out)."""
    make_transaction(
        session, booking_date=day, amount_cents=-cents, counterparty_name=name, **fields
    )


# --- labels -----------------------------------------------------------------


def test_labels_per_month_are_net_and_include_unlabelled(session: Session) -> None:
    holiday = make_label(session, "Vakantie")
    attach(
        session,
        make_transaction(session, booking_date=date(2026, 1, 5), amount_cents=-80000),
        holiday,
    )
    attach(
        session,
        make_transaction(session, booking_date=date(2026, 3, 5), amount_cents=5000),
        holiday,
    )
    spend(session, date(2026, 2, 1), 1000)
    data = labels_per_month(session, EVERYTHING, EXPENSES, MONTHS)
    assert [(row.name, row.values) for row in data.rows] == [
        ("Vakantie", [80000, 0, -5000]),
        ("Zonder label", [0, 1000, 0]),
    ]


def test_labels_with_only_income_are_left_out_of_expenses(session: Session) -> None:
    attach(session, make_transaction(session, amount_cents=300000), make_label(session, "Salaris"))
    assert labels_per_month(session, EVERYTHING, EXPENSES, MONTHS).rows == []
    income = labels_per_month(session, EVERYTHING, Measure.INCOME, MONTHS)
    assert [row.name for row in income.rows] == ["Salaris"]


def test_main_labels_include_their_sublabels_and_never_overlap(session: Session) -> None:
    home = make_label(session, "Wonen")
    attach(
        session,
        make_transaction(session, amount_cents=-90000),
        make_label(session, "Huur", parent=home),
    )
    attach(session, make_transaction(session, amount_cents=-10000), home)
    attach(session, make_transaction(session, amount_cents=-5000), make_label(session, "Eten"))
    data = labels_per_month(session, EVERYTHING, EXPENSES, MONTHS)
    assert [(row.name, row.total) for row in data.rows] == [("Wonen", 100000), ("Eten", 5000)]
    assert data.month_totals == [105000, 0, 0]


def test_one_main_label_is_split_over_its_sublabels(session: Session) -> None:
    home = make_label(session, "Wonen")
    attach(
        session,
        make_transaction(session, amount_cents=-90000),
        make_label(session, "Huur", parent=home),
    )
    attach(session, make_transaction(session, amount_cents=-10000), home)
    only_home = replace(EVERYTHING, labels_any=(home.id,))
    data = label_distribution(session, only_home, EXPENSES)
    assert [(item.name, item.value) for item in data.items] == [
        ("Huur", 90000),
        ("Wonen (overig)", 10000),
    ]


def test_distribution_shares_use_the_expenses_of_the_selection(session: Session) -> None:
    groceries = make_label(session, "Boodschappen")
    attach(session, make_transaction(session, amount_cents=-3000), groceries)
    spend(session, date(2026, 1, 20), 1000)
    make_transaction(session, amount_cents=300000)  # salary is not a negative expense
    data = label_distribution(session, EVERYTHING, EXPENSES)
    assert data.total == 4000
    assert [(item.name, item.value, item.share) for item in data.items] == [
        ("Boodschappen", 3000, Decimal("75.0")),
        ("Zonder label", 1000, Decimal("25.0")),
    ]


def test_total_is_net_when_filtering_on_a_label(session: Session) -> None:
    holiday = make_label(session, "Vakantie")
    attach(session, make_transaction(session, amount_cents=-240000), holiday)
    attach(session, make_transaction(session, amount_cents=35000), holiday)
    by_label = in_period(TransactionFilter(labels_any=(holiday.id,)), QUARTER)
    assert total_of(session, by_label, EXPENSES) == 205000
    assert total_of(session, EVERYTHING, EXPENSES) == 240000


def test_internal_transfers_are_left_out(session: Session) -> None:
    spend(session, date(2026, 1, 3), 50000, is_internal_transfer=True)
    assert total_of(session, EVERYTHING, EXPENSES) == 0


def test_share_needs_a_positive_whole() -> None:
    assert share(1, 3) == Decimal("33.3")
    assert share(1, 0) is None


# --- trends -----------------------------------------------------------------


def test_trend_per_month_with_moving_average(session: Session) -> None:
    for month, cents in ((1, 3000), (2, 6000), (3, 9000)):
        spend(session, date(2026, month, 10), cents)
    trend = monthly_trend(session, EVERYTHING, EXPENSES, MONTHS)
    assert trend.values == [3000, 6000, 9000]
    assert trend.averages == [None, None, 6000]


def test_moving_average_rounds_half_up() -> None:
    assert moving_average([1, 1, 2, 2], 3) == [None, None, 1, 2]  # 4/3 -> 1, 5/3 -> 2


def test_year_comparison_puts_the_same_months_side_by_side(session: Session) -> None:
    spend(session, date(2025, 3, 10), 1000)
    spend(session, date(2026, 3, 10), 1500)
    spend(session, date(2026, 4, 10), 700)
    years = year_comparison(session, TransactionFilter(include_transfers=False), EXPENSES)
    assert [row.year for row in years] == [2025, 2026]
    assert years[0].values[2] == 1000
    assert years[1].values[2] == 1500
    assert years[0].values[0] is None  # before the first transaction
    assert years[1].values[4] is None  # after the last transaction
    assert years[1].total == 2200


# --- patterns ---------------------------------------------------------------


def test_per_weekday_counts_single_transactions(session: Session) -> None:
    spend(session, date(2026, 1, 5), 1000)  # Monday
    spend(session, date(2026, 1, 12), 3000)  # Monday
    spend(session, date(2026, 1, 11), 500)  # Sunday
    make_transaction(session, booking_date=date(2026, 1, 11), amount_cents=9900)  # income
    days = per_weekday(session, EVERYTHING, EXPENSES)
    assert [day.weekday for day in days] == [1, 2, 3, 4, 5, 6, 7]
    assert (days[0].total, days[0].count, days[0].average) == (4000, 2, 2000)
    assert (days[6].total, days[6].count) == (500, 1)


def test_histogram_bins_are_lower_inclusive(session: Session) -> None:
    for cents in (499, 500, 999, 300000):
        spend(session, date(2026, 1, 5), cents)
    bins = amount_histogram(session, EVERYTHING, EXPENSES)
    assert (bins[0].low, bins[0].high, bins[0].count) == (0, 500, 1)
    assert (bins[1].low, bins[1].high, bins[1].count, bins[1].total) == (500, 1000, 2, 1499)
    assert (bins[-1].low, bins[-1].high, bins[-1].count) == (250000, None, 1)


# --- counterparties ---------------------------------------------------------


def test_per_counterparty_totals_averages_and_dates(session: Session) -> None:
    spend(session, date(2026, 1, 5), 1000, "Bakker")
    spend(session, date(2026, 2, 5), 2001, "Bakker")
    spend(session, date(2026, 1, 9), 50000, "Verhuurder")
    make_transaction(session, amount_cents=300000, counterparty_name="Werkgever")
    data = per_counterparty(session, EVERYTHING, EXPENSES)
    assert data.total_count == 2
    first, second = data.items
    assert (first.name, first.total) == ("Verhuurder", 50000)
    assert (second.name, second.count, second.average) == ("Bakker", 2, 1501)
    assert (second.first_date, second.last_date) == (date(2026, 1, 5), date(2026, 2, 5))


def test_recurring_payments_need_three_similar_months(session: Session) -> None:
    for month, cents in ((1, 1799), (2, 1799), (3, 1899)):
        spend(session, date(2026, month, 8), cents, "Streamdienst")
    for month, cents in ((1, 1000), (2, 1000)):
        spend(session, date(2026, month, 8), cents, "Krant")
    found = recurring_payments(session, EVERYTHING, EXPENSES)
    assert [(item.name, item.typical_amount, len(item.months)) for item in found] == [
        ("Streamdienst", 1799, 3)
    ]
    assert (found[0].first_month, found[0].last_month) == (date(2026, 1, 1), date(2026, 3, 1))


def test_irregular_amounts_are_not_recurring(session: Session) -> None:
    year = Period(PeriodChoice.CUSTOM, date(2026, 1, 1), date(2026, 12, 31))
    for month, cents in enumerate((5000, 5100, 4950, 9000, 2000, 12000, 3000), start=1):
        spend(session, date(2026, month, 3), cents, "Supermarkt")
    assert recurring_payments(session, in_period(TransactionFilter(), year), EXPENSES) == []


def test_unlabelled_group_ignores_income(session: Session) -> None:
    make_transaction(session, booking_date=date(2026, 1, 25), amount_cents=300000)
    spend(session, date(2026, 1, 3), 1000)
    rows = labels_per_month(session, EVERYTHING, EXPENSES, MONTHS).rows
    assert [(row.name, row.values) for row in rows] == [("Zonder label", [1000, 0, 0])]
