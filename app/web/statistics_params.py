"""Parameters of the statistics page, and links to the transaction list and other views."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from urllib.parse import urlencode

from starlette.datastructures import ImmutableMultiDict

from app.db.queries import TransactionFilter
from app.services.period import Period, PeriodChoice, choose_period
from app.services.statistics.common import Measure, in_period, parse_measure
from app.web.filter_params import (
    DATE_FROM,
    DATE_TO,
    HIDE_TRANSFERS,
    LABEL,
    PAGE,
    SORT,
    UNLABELED,
    WITHOUT_LABEL,
    MultiValues,
    filter_from_params,
)

VIEW = "weergave"
PERIOD = "periode"
MEASURE = "maatstaf"
# Parameters that are not part of the user's filter: the view and the period are separate.
NOT_FILTER_KEYS = {VIEW, PERIOD, MEASURE, DATE_FROM, DATE_TO, HIDE_TRANSFERS, PAGE, SORT}
LABEL_KEYS = (LABEL, WITHOUT_LABEL, UNLABELED)


class View(StrEnum):
    """The statistics views (tabs); the values are URL parameter values."""

    LABELS = "labels"
    DISTRIBUTION = "verdeling"
    TREND = "trend"
    YEARS = "jaren"
    COUNTERPARTIES = "tegenpartijen"
    RECURRING = "terugkerend"
    PATTERNS = "patronen"


VIEW_NAMES = {
    View.LABELS: "Labels per maand",
    View.DISTRIBUTION: "Verdeling",
    View.TREND: "Trend",
    View.YEARS: "Jaarvergelijking",
    View.COUNTERPARTIES: "Tegenpartijen",
    View.RECURRING: "Terugkerende posten",
    View.PATTERNS: "Weekdag en bedragen",
}


@dataclass(frozen=True)
class Selection:
    """What the user asked for: view, period, measure and filter."""

    view: View
    period: Period
    measure: Measure
    search: TransactionFilter  # limited to the period, without internal transfers
    filter_pairs: list[tuple[str, str]]  # the filter parameters, without view and period
    errors: list[str]

    def transactions_link(self, *, drop: Iterable[str] = (), **extra: str | int) -> str:
        """The transaction list of this selection, with parameters replaced or added."""
        overrides = {
            DATE_FROM: self.period.start.isoformat(),
            DATE_TO: self.period.end.isoformat(),
            HIDE_TRANSFERS: "1",
        } | {key: str(value) for key, value in extra.items()}
        dropped = set(drop) | set(overrides)
        kept = [(key, value) for key, value in self.filter_pairs if key not in dropped]
        return "/transacties?" + urlencode([*kept, *overrides.items()])

    def page_link(self, view: View) -> str:
        """Another statistics view of the same selection."""
        period = [(PERIOD, self.period.choice.value)]
        if self.period.choice == PeriodChoice.CUSTOM:
            period += [
                (DATE_FROM, self.period.start.isoformat()),
                (DATE_TO, self.period.end.isoformat()),
            ]
        pairs = [*self.filter_pairs, *period, (MEASURE, self.measure.value), (VIEW, view.value)]
        return "/statistieken?" + urlencode(pairs)


def read_selection(params: MultiValues, today: date) -> Selection:
    """The selection from the URL; unusable input is reported and replaced by defaults."""
    period, period_error = choose_period(
        period_choice(params), text(params, DATE_FROM), text(params, DATE_TO), today
    )
    pairs = filter_pairs(params)
    parsed = filter_from_params(ImmutableMultiDict(pairs))
    errors = [*parsed.errors, *([period_error] if period_error else [])]
    return Selection(
        view=parse_view(text(params, VIEW)),
        period=period,
        measure=parse_measure(text(params, MEASURE)),
        search=in_period(parsed.search, period),
        filter_pairs=pairs,
        errors=errors,
    )


def period_choice(params: MultiValues) -> str:
    """The chosen period; dates without a choice (from the transaction list) mean a custom range."""
    choice = text(params, PERIOD)
    if not choice and (text(params, DATE_FROM) or text(params, DATE_TO)):
        return PeriodChoice.CUSTOM.value
    return choice


def filter_pairs(params: MultiValues) -> list[tuple[str, str]]:
    """The non-empty filter parameters, in their original order."""
    return [
        (key, str(value))
        for key, value in params.multi_items()
        if key not in NOT_FILTER_KEYS and str(value) != ""
    ]


def parse_view(value: str) -> View:
    """The chosen view, or the first one."""
    try:
        return View(value)
    except ValueError:
        return View.LABELS


def text(params: MultiValues, key: str) -> str:
    """The trimmed value of a parameter, or ""."""
    return str(params.get(key) or "").strip()
