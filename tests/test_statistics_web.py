"""Tests for the statistics page: every view, the filter and the links."""

import json
import re
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.datastructures import ImmutableMultiDict

from app.db.models import Label
from app.db.queries import TransactionFilter
from app.services.period import Period, PeriodChoice
from app.services.statistics.common import Measure, in_period
from app.services.statistics.labels import LabelGroup, LabelMonths, LabelsPerMonth
from app.services.statistics.patterns import AmountBin
from app.web.statistics_charts import bin_label, bin_link, labels_month_chart
from app.web.statistics_params import Selection, View, read_selection
from tests.factories import attach, make_label, make_transaction

QUARTER = "periode=eigen&van=2026-01-01&tot=2026-03-31"
TODAY = date(2026, 12, 3)


def seed(session: Session) -> Label:
    """A few expenses, one labelled, and a salary."""
    groceries = make_label(session, "Boodschappen")
    attach(
        session,
        make_transaction(
            session, booking_date=date(2026, 1, 5), amount_cents=-4500, counterparty_name="Winkel"
        ),
        groceries,
    )
    make_transaction(
        session, booking_date=date(2026, 2, 7), amount_cents=-1799, counterparty_name="Streamdienst"
    )
    make_transaction(
        session, booking_date=date(2026, 1, 25), amount_cents=300000, counterparty_name="Werkgever"
    )
    session.commit()
    return groceries


def chart_json(html: str, element_id: str) -> dict[str, Any]:
    """The JSON of one chart on the page."""
    match = re.search(
        rf'<script type="application/json" id="{element_id}">(.*?)</script>', html, re.S
    )
    assert match, element_id
    data: dict[str, Any] = json.loads(match.group(1))
    return data


def query_of(link: str) -> dict[str, list[str]]:
    """The parameters of a link."""
    return parse_qs(urlparse(link).query)


def selection_for(query: str) -> Selection:
    """The selection the page would read from this query string."""
    pairs = [(key, value) for key, values in parse_qs(query).items() for value in values]
    return read_selection(ImmutableMultiDict(pairs), TODAY)


def test_empty_database_shows_a_message(client: TestClient) -> None:
    assert "Er zijn nog geen transacties" in client.get("/statistieken").text


@pytest.mark.parametrize("view", list(View))
def test_every_view_renders(client: TestClient, session: Session, view: View) -> None:
    seed(session)
    response = client.get(f"/statistieken?weergave={view.value}&{QUARTER}")
    assert response.status_code == 200
    assert 'aria-current="page"' in response.text


@pytest.mark.parametrize(
    ("view", "chart_ids"),
    [
        (View.LABELS, ["labels-data"]),
        (View.DISTRIBUTION, ["distribution-data"]),
        (View.TREND, ["trend-data"]),
        (View.YEARS, ["years-data"]),
        (View.PATTERNS, ["weekday-data", "histogram-data"]),
    ],
)
def test_every_chart_has_a_table(
    client: TestClient, session: Session, view: View, chart_ids: list[str]
) -> None:
    seed(session)
    html = client.get(f"/statistieken?weergave={view.value}&{QUARTER}").text
    for chart_id in chart_ids:
        assert chart_json(html, chart_id)["links"]
    assert html.count("<summary>Tabel</summary>") == len(chart_ids)


def test_labels_view_shows_label_and_unlabelled_rows(client: TestClient, session: Session) -> None:
    seed(session)
    data = chart_json(client.get(f"/statistieken?{QUARTER}").text, "labels-data")
    assert data["labels"] == ["jan 2026", "feb 2026", "mrt 2026"]
    assert [(item["name"], item["values"]) for item in data["datasets"]] == [
        ("Boodschappen", [4500, 0, 0]),
        ("Zonder label", [0, 1799, 0]),
    ]


def test_income_measure(client: TestClient, session: Session) -> None:
    seed(session)
    html = client.get(f"/statistieken?weergave=tegenpartijen&maatstaf=inkomsten&{QUARTER}").text
    assert "Werkgever" in html
    assert "Streamdienst" not in html


def test_label_filter_limits_the_statistics(client: TestClient, session: Session) -> None:
    groceries = seed(session)
    html = client.get(f"/statistieken?weergave=trend&label={groceries.id}&{QUARTER}").text
    assert "Trend van Boodschappen" in html
    assert chart_json(html, "trend-data")["datasets"][0]["values"] == [4500, 0, 0]


@pytest.mark.parametrize("view", list(View))
@pytest.mark.parametrize(
    "label_filter",
    ["label={id}", "label={id}&labelmodus=alle", "niet_label={id}", "zonder_label=1"],
)
def test_every_view_renders_with_label_filters(
    client: TestClient, session: Session, view: View, label_filter: str
) -> None:
    groceries = seed(session)
    query = label_filter.format(id=groceries.id)
    response = client.get(f"/statistieken?weergave={view.value}&{query}&q=w&{QUARTER}")
    assert response.status_code == 200


def test_labels_view_with_label_filters(client: TestClient, session: Session) -> None:
    groceries = seed(session)
    only = chart_json(
        client.get(f"/statistieken?label={groceries.id}&{QUARTER}").text, "labels-data"
    )
    assert [item["name"] for item in only["datasets"]] == ["Boodschappen"]
    others = client.get(f"/statistieken?niet_label={groceries.id}&{QUARTER}").text
    assert [item["name"] for item in chart_json(others, "labels-data")["datasets"]] == [
        "Zonder label"
    ]


def test_dates_from_the_transaction_list_become_a_custom_period() -> None:
    selection = selection_for("van=2026-02-01&tot=2026-02-28&q=winkel")
    assert selection.period.choice == PeriodChoice.CUSTOM
    assert (selection.period.start, selection.period.end) == (date(2026, 2, 1), date(2026, 2, 28))
    assert selection.search.text == "winkel"
    assert selection.search.include_transfers is False


def test_bad_period_is_reported() -> None:
    selection = selection_for("periode=eigen&van=2026-02-01")
    assert selection.period.choice == PeriodChoice.LAST_12_MONTHS
    assert selection.errors


def test_transactions_link_keeps_the_filter_and_adds_the_period() -> None:
    selection = selection_for(f"q=winkel&rekening=2&weergave=trend&maatstaf=uitgaven&{QUARTER}")
    params = query_of(selection.transactions_link(tegenpartij="Bakker"))
    assert params == {
        "q": ["winkel"],
        "rekening": ["2"],
        "van": ["2026-01-01"],
        "tot": ["2026-03-31"],
        "zonder_overboekingen": ["1"],
        "tegenpartij": ["Bakker"],
    }


def test_page_link_switches_the_view_and_keeps_the_rest() -> None:
    selection = selection_for(f"q=winkel&maatstaf=inkomsten&{QUARTER}")
    params = query_of(selection.page_link(View.YEARS))
    assert params["weergave"] == ["jaren"]
    assert params["maatstaf"] == ["inkomsten"]
    assert params["q"] == ["winkel"]
    assert (params["van"], params["tot"]) == (["2026-01-01"], ["2026-03-31"])


def test_filters_from_the_transaction_list_travel_along(
    client: TestClient, session: Session
) -> None:
    seed(session)
    html = client.get(f"/statistieken?richting=uit&min=10,00&{QUARTER}").text
    assert '<input type="hidden" name="richting" value="uit">' in html
    assert "bedrag vanaf" in html


def test_stacked_chart_folds_small_labels_into_other() -> None:
    selection = selection_for(QUARTER)
    months = selection.period.months
    rows = [
        LabelMonths(LabelGroup(Label(id=number, name=f"L{number}")), [100 - number, 0, 0])
        for number in range(9)
    ]
    data = labels_month_chart(LabelsPerMonth(months, rows), selection)
    names = [item["name"] for item in data["datasets"]]
    assert names == ["L0", "L1", "L2", "L3", "L4", "L5", "Overige labels"]
    assert data["datasets"][-1]["values"] == [94 + 93 + 92, 0, 0]
    assert len(data["links"]) == len(names)


def test_label_segment_links_to_that_label_and_month() -> None:
    selection = selection_for(QUARTER)
    rows = [LabelMonths(LabelGroup(Label(id=7, name="Wonen")), [100, 0, 0])]
    data = labels_month_chart(LabelsPerMonth(selection.period.months, rows), selection)
    params = query_of(data["links"][0][1])
    assert (params["label"], params["van"], params["tot"]) == (
        ["7"],
        ["2026-02-01"],
        ["2026-02-28"],
    )


def test_amount_ranges_and_their_links() -> None:
    selection = selection_for(f"maatstaf=uitgaven&{QUARTER}")
    middle = AmountBin(1000, 2500, 3, 4500)
    last = AmountBin(250000, None, 1, 300000)
    assert bin_label(middle) == "€ 10 tot 25"
    assert bin_label(last) == "€ 2.500 en meer"
    params = query_of(bin_link(middle, selection))
    assert (params["min"], params["max"], params["richting"]) == (["10,00"], ["24,99"], ["uit"])
    assert "max" not in query_of(bin_link(last, selection))


def test_transactions_page_links_to_statistics_of_the_search(
    client: TestClient, session: Session
) -> None:
    seed(session)
    html = client.get("/transacties?q=winkel").text
    assert 'href="/statistieken?q=winkel"' in html


def test_transactions_page_keeps_counterparty_and_weekday(
    client: TestClient, session: Session
) -> None:
    seed(session)
    html = client.get("/transacties?tegenpartij=Winkel&weekdag=1").text
    assert 'name="tegenpartij" value="Winkel" checked' in html
    assert "Alleen op maandag" in html
    assert "€ 45,00" in html


def test_in_period_ignores_transfers_and_sets_dates() -> None:
    period = Period(PeriodChoice.CUSTOM, date(2026, 1, 1), date(2026, 1, 31))
    search = in_period(TransactionFilter(text="x"), period)
    assert (search.date_from, search.date_to, search.include_transfers) == (
        period.start,
        period.end,
        False,
    )
    assert Measure("inkomsten").sign == 1


def test_main_label_links_to_its_sublabels(client: TestClient, session: Session) -> None:
    home = make_label(session, "Wonen")
    rent = make_label(session, "Huur", parent=home)
    attach(
        session, make_transaction(session, booking_date=date(2026, 1, 5), amount_cents=-900), rent
    )
    attach(
        session, make_transaction(session, booking_date=date(2026, 1, 6), amount_cents=-100), home
    )
    session.commit()
    overview = client.get(f"/statistieken?weergave=verdeling&{QUARTER}").text
    split = re.search(r'href="([^"]+)">per sublabel</a>', overview)
    assert split is not None
    assert query_of(split.group(1).replace("&amp;", "&"))["label"] == [str(home.id)]
    detail = client.get(split.group(1).replace("&amp;", "&")).text
    own_part = re.search(r'href="([^"]+)">Wonen \(overig\)</a>', detail)
    assert own_part is not None
    params = query_of(own_part.group(1).replace("&amp;", "&"))
    assert (params["label"], params["niet_label"]) == ([str(home.id)], [str(rent.id)])
