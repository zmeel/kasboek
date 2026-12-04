"""Tests for searching: pages, totals and sorting."""

from datetime import date

from sqlalchemy.orm import Session

from app.db.models import KIND_TAG
from app.db.queries import TransactionFilter
from app.services.search_service import (
    PAGE_SIZE,
    SortOrder,
    calculate_totals,
    get_transaction,
    search_transactions,
)
from tests.factories import attach, make_label, make_transaction


def test_totals_cover_all_results_not_just_the_page(session: Session) -> None:
    for day in range(1, 61):
        make_transaction(session, booking_date=date(2026, 1, 1 + day % 28), amount_cents=-100)
    make_transaction(session, amount_cents=5000)
    page = search_transactions(session, TransactionFilter())
    assert len(page.transactions) == PAGE_SIZE
    assert (page.totals.count, page.page_count) == (61, 2)
    assert (page.totals.income_cents, page.totals.expense_cents) == (5000, -6000)
    assert page.totals.net_cents == -1000


def test_page_number_is_clamped(session: Session) -> None:
    make_transaction(session)
    assert search_transactions(session, TransactionFilter(), page=99).page == 1


def test_sort_orders(session: Session) -> None:
    make_transaction(session, description="oud", booking_date=date(2025, 1, 1), amount_cents=-50)
    make_transaction(session, description="nieuw", booking_date=date(2026, 1, 1), amount_cents=900)
    make_transaction(session, description="duur", booking_date=date(2025, 6, 1), amount_cents=-999)
    first = {
        order: search_transactions(session, TransactionFilter(), order=order).transactions[0]
        for order in SortOrder
    }
    assert first[SortOrder.NEWEST].description == "nieuw"
    assert first[SortOrder.OLDEST].description == "oud"
    assert first[SortOrder.LARGEST_OUT].description == "duur"
    assert first[SortOrder.LARGEST_IN].description == "nieuw"


def test_empty_result_has_zero_totals(session: Session) -> None:
    totals = calculate_totals(session, TransactionFilter(text="bestaat niet"))
    assert (totals.count, totals.income_cents, totals.expense_cents) == (0, 0, 0)


def test_get_transaction_loads_label_and_tags(session: Session) -> None:
    transaction = make_transaction(session)
    attach(session, transaction, make_label(session, "Huur", parent=make_label(session, "Wonen")))
    attach(session, transaction, make_label(session, "Vast", kind=KIND_TAG))
    session.commit()
    session.expunge_all()
    loaded = get_transaction(session, transaction.id)
    assert loaded is not None
    session.expunge_all()
    assert loaded.label is not None and loaded.label.path == "Wonen / Huur"
    assert [tag.name for tag in loaded.tags] == ["Vast"]


def test_internal_transfers_are_counted_but_not_income_or_expense(session: Session) -> None:
    make_transaction(session, amount_cents=-50000, is_internal_transfer=True)
    make_transaction(session, amount_cents=50000, is_internal_transfer=True)
    make_transaction(session, amount_cents=-250)
    totals = calculate_totals(session, TransactionFilter())
    assert (totals.count, totals.transfer_count) == (3, 2)
    assert (totals.income_cents, totals.expense_cents) == (0, -250)
