"""Tests for the financial overview, including figures checked by hand on fixture files."""

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.services.dashboard_service import (
    Summary,
    build_dashboard,
    has_transactions,
    monthly_totals,
    period_summary,
    top_counterparties,
    top_expense_labels,
    unlabeled_count,
)
from app.services.import_service import run_import
from app.services.period import Period, PeriodChoice
from tests.factories import attach, make_label, make_transaction
from tests.helpers import fixture_bytes

FIRST_QUARTER = Period(PeriodChoice.CUSTOM, date(2026, 1, 1), date(2026, 3, 31))
JANUARY = Period(PeriodChoice.CUSTOM, date(2026, 1, 1), date(2026, 1, 31))


def import_all_fixtures(session: Session) -> None:
    """Both overlapping checking exports and the savings export."""
    for name in ("ing_checking_jan_feb.csv", "ing_checking_feb_mar.csv", "ing_savings.csv"):
        run_import(session, name, fixture_bytes(name))


def test_key_figures_match_the_fixture_files_checked_by_hand(session: Session) -> None:
    # Income: salary 3.000,00 + interest 3,12. Expenses: energy 120,00, two coffees of
    # 2,50, bakery 4,50, rent 950,00 and car 2.500,00. The 500,00 to savings is internal.
    import_all_fixtures(session)
    summary = period_summary(session, FIRST_QUARTER)
    assert (summary.income_cents, summary.expense_cents) == (300312, 357950)
    assert summary.net_cents == -57638
    assert summary.savings_rate == Decimal("-19.2")


def test_monthly_totals_of_the_fixture_files(session: Session) -> None:
    import_all_fixtures(session)
    months = monthly_totals(session, FIRST_QUARTER)
    assert [(item.income_cents, item.expense_cents) for item in months] == [
        (300000, 12500),
        (0, 450),
        (312, 345000),
    ]


def test_wealth_of_the_fixture_files(session: Session) -> None:
    # End of Jan: checking 3.450,00 (savings not imported yet). End of Feb: 2.945,50 +
    # 10.500,00. End of Mar: checking -504,50 + savings 10.503,12.
    import_all_fixtures(session)
    dashboard = build_dashboard(session, FIRST_QUARTER, today=date(2026, 12, 3))
    assert dashboard.wealth.total_cents == 999862
    assert dashboard.wealth.day == date(2026, 3, 31)
    assert dashboard.wealth_series.totals == [345000, 1344550, 999862]


def test_months_without_transactions_are_zero(session: Session) -> None:
    make_transaction(session, booking_date=date(2026, 3, 5), amount_cents=-100)
    months = monthly_totals(session, FIRST_QUARTER)
    assert [item.month for item in months] == [date(2026, m, 1) for m in (1, 2, 3)]
    assert [item.expense_cents for item in months] == [0, 0, 100]


def test_internal_transfers_are_not_income_or_expenses(session: Session) -> None:
    make_transaction(session, amount_cents=-50000, is_internal_transfer=True)
    make_transaction(session, amount_cents=-1000)
    assert period_summary(session, JANUARY) == Summary(0, 1000)


def test_savings_rate_needs_income() -> None:
    assert Summary(0, 1000).savings_rate is None
    assert Summary(300000, 200000).savings_rate == Decimal("33.3")


def test_label_totals_are_net_and_ordered_by_expenses(session: Session) -> None:
    groceries, holiday, salary = (
        make_label(session, n) for n in ("Boodschappen", "Vakantie", "Salaris")
    )
    attach(session, make_transaction(session, amount_cents=-1000), groceries)
    attach(session, make_transaction(session, amount_cents=-240000), holiday)
    attach(session, make_transaction(session, amount_cents=35000), holiday)  # refund
    attach(session, make_transaction(session, amount_cents=300000), salary)
    totals = top_expense_labels(session, JANUARY)
    assert [(item.label.name, item.expense_cents, item.count) for item in totals] == [
        ("Vakantie", 205000, 2),
        ("Boodschappen", 1000, 1),
    ]


def test_top_labels_are_limited_to_ten(session: Session) -> None:
    for number in range(12):
        attach(
            session,
            make_transaction(session, amount_cents=-100 - number),
            make_label(session, f"L{number}"),
        )
    assert len(top_expense_labels(session, JANUARY)) == 10


def test_label_totals_leave_out_other_periods_and_transfers(session: Session) -> None:
    label = make_label(session, "Wonen")
    attach(session, make_transaction(session, amount_cents=-1000), label)
    attach(session, make_transaction(session, amount_cents=-500, is_internal_transfer=True), label)
    attach(
        session, make_transaction(session, amount_cents=-700, booking_date=date(2026, 2, 1)), label
    )
    assert top_expense_labels(session, JANUARY)[0].expense_cents == 1000


def test_top_labels_are_main_labels_including_their_sublabels(session: Session) -> None:
    home = make_label(session, "Wonen")
    rent = make_label(session, "Huur", parent=home)
    attach(session, make_transaction(session, amount_cents=-90000), rent)
    attach(session, make_transaction(session, amount_cents=-1000), home)
    totals = top_expense_labels(session, JANUARY)
    assert [(item.label.name, item.expense_cents, item.count) for item in totals] == [
        ("Wonen", 91000, 2)
    ]


def test_counterparties_are_net_and_skip_unnamed_and_transfers(session: Session) -> None:
    make_transaction(session, counterparty_name="Winkel", amount_cents=-3000)
    make_transaction(session, counterparty_name="Winkel", amount_cents=1000)
    make_transaction(session, counterparty_name="Verhuurder", amount_cents=-95000)
    make_transaction(session, counterparty_name=None, amount_cents=-99999)
    make_transaction(
        session, counterparty_name="Spaarrekening", amount_cents=-99999, is_internal_transfer=True
    )
    totals = top_counterparties(session, JANUARY)
    assert [(item.name, item.expense_cents, item.count) for item in totals] == [
        ("Verhuurder", 95000, 1),
        ("Winkel", 2000, 2),
    ]


def test_unlabeled_count_skips_labelled_and_transfers(session: Session) -> None:
    make_transaction(session)
    attach(session, make_transaction(session), make_label(session, "Iets"))
    make_transaction(session, is_internal_transfer=True)
    assert unlabeled_count(session, JANUARY) == 1


def test_dashboard_lists_accounts_with_their_last_import(session: Session) -> None:
    import_all_fixtures(session)
    dashboard = build_dashboard(session, FIRST_QUARTER, today=date(2026, 12, 3))
    assert len(dashboard.accounts) == 2
    assert all(row.last_import is not None for row in dashboard.accounts)


def test_has_transactions(session: Session) -> None:
    assert not has_transactions(session)
    make_transaction(session)
    assert has_transactions(session)
