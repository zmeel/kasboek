"""Tests for the overview page and its chart data."""

import json
import re
from datetime import date
from typing import Any

from fastapi.testclient import TestClient

from app.db.models import Account
from app.services.import_service import run_import
from app.services.period import Period, PeriodChoice
from app.services.wealth_service import AccountLine, WealthSeries
from app.web.charts import MAX_ACCOUNT_LINES, OTHER_ACCOUNTS, month_link, wealth_chart
from tests.helpers import fixture_bytes

FIRST_QUARTER = "/?periode=eigen&van=2026-01-01&tot=2026-03-31"


def import_fixtures(client: TestClient) -> None:
    """Import the checking and savings fixtures through the import service."""
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        for name in ("ing_checking_jan_feb.csv", "ing_checking_feb_mar.csv", "ing_savings.csv"):
            run_import(session, name, fixture_bytes(name))


def chart_data(html: str, element_id: str) -> dict[str, Any]:
    """The JSON of one chart on the page."""
    match = re.search(
        rf'<script type="application/json" id="{element_id}">(.*?)</script>', html, re.S
    )
    assert match, element_id
    data: dict[str, Any] = json.loads(match.group(1))
    return data


def dataset(chart: dict[str, Any], name: str) -> list[int | None]:
    """The values of the dataset with this name."""
    matches = [item["values"] for item in chart["datasets"] if item["name"] == name]
    assert matches, name
    values: list[int | None] = matches[0]
    return values


def test_overview_shows_key_figures_of_the_period(client: TestClient) -> None:
    import_fixtures(client)
    html = client.get(FIRST_QUARTER).text
    assert "€ 3.003,12" in html  # income
    assert "€ 3.579,50" in html  # expenses
    assert "-€ 576,38" in html  # net
    assert "-19,2%" in html  # savings rate
    assert "€ 9.998,62" in html  # wealth


def test_overview_has_chart_data_and_tables(client: TestClient) -> None:
    import_fixtures(client)
    html = client.get(FIRST_QUARTER).text
    monthly = chart_data(html, "monthly-data")
    assert monthly["labels"] == ["jan 2026", "feb 2026", "mrt 2026"]
    assert dataset(monthly, "Uitgaven") == [12500, 450, 345000]
    assert dataset(chart_data(html, "wealth-data"), "Totaal") == [345000, 1344550, 999862]
    assert "chart.umd.min.js" in html
    assert html.count("<summary>Tabel</summary>") == 2


def test_overview_links_to_unlabeled_transactions(client: TestClient) -> None:
    import_fixtures(client)
    html = client.get(FIRST_QUARTER).text
    assert "nog geen label" in html
    assert (
        "/transacties?van=2026-01-01&amp;tot=2026-03-31&amp;zonder_overboekingen=1&amp;zonder_label=1"
        in html
    )


def test_presets_are_offered_and_the_chosen_one_marked(client: TestClient) -> None:
    import_fixtures(client)
    html = client.get("/?periode=vorig_jaar").text
    assert 'href="/?periode=vorig_jaar" aria-current="page"' in html
    assert "01-01-2025 t/m 31-12-2025" in html


def test_bad_custom_range_shows_a_message(client: TestClient) -> None:
    import_fixtures(client)
    html = client.get("/?periode=eigen&van=2026-01-01").text
    assert "zowel een begin- als een einddatum" in html


def test_static_chart_files_are_served_locally(client: TestClient) -> None:
    assert client.get("/static/chart.umd.min.js").status_code == 200
    assert client.get("/static/charts.js").status_code == 200


def test_month_link_stays_inside_the_period() -> None:
    period = Period(PeriodChoice.CUSTOM, date(2026, 1, 10), date(2026, 3, 31))
    link = month_link(date(2026, 1, 1), period)
    assert link == "/transacties?van=2026-01-10&tot=2026-01-31&zonder_overboekingen=1"


def test_small_accounts_are_folded_beyond_the_palette() -> None:
    lines = [
        AccountLine(Account(account_number=f"N{number}", name=f"Rekening {number}"), [number * 100])
        for number in range(MAX_ACCOUNT_LINES + 2)
    ]
    data = wealth_chart(WealthSeries([date(2026, 1, 1)], lines))
    names = [item["name"] for item in data["datasets"]]
    assert len(names) == MAX_ACCOUNT_LINES + 1  # the total plus the accounts
    assert names[-1] == OTHER_ACCOUNTS
    assert dataset(data, OTHER_ACCOUNTS) == [0 + 100 + 200]
    assert dataset(data, "Totaal") == [sum(number * 100 for number in range(MAX_ACCOUNT_LINES + 2))]
