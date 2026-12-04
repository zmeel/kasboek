"""Chart data (for static/charts.js) of the statistics views, with links per bar or point."""

from dataclasses import replace
from datetime import date
from typing import Any

from app.money import format_plain_amount, group_thousands
from app.services.period import end_of_month
from app.services.statistics.common import MEASURE_NAMES, Measure
from app.services.statistics.labels import Distribution, LabelGroup, LabelMonths, LabelsPerMonth
from app.services.statistics.patterns import AmountBin, WeekdayTotal
from app.services.statistics.trends import MOVING_AVERAGE_MONTHS, Trend, YearValues
from app.web.charts import (
    NEUTRAL_COLOR,
    OTHER_COLOR,
    PALETTE_SIZE,
    TEXT_COLOR,
    bars,
    chart,
    line,
    series_color,
)
from app.web.filter_params import (
    AMOUNT_MAX,
    AMOUNT_MIN,
    DIRECTION,
    LABEL,
    UNLABELED,
    WEEKDAY,
    WITHOUT_LABEL,
)
from app.web.statistics_params import LABEL_KEYS, Selection
from app.web.templating import MONTH_ABBREVIATIONS, WEEKDAY_ABBREVIATIONS, format_month

OTHER_LABELS = "Overige labels"
MAX_DISTRIBUTION_BARS = 15
CENTS_PER_EURO = 100
DIRECTION_VALUES = {Measure.EXPENSES: "uit", Measure.INCOME: "in"}


def measure_color(measure: Measure) -> str:
    """Expenses and income keep the colours they have on the overview."""
    return series_color(0) if measure is Measure.INCOME else series_color(1)


def month_bounds(month: date, selection: Selection) -> dict[str, str]:
    """van/tot parameters of the part of the month inside the period."""
    start = max(month, selection.period.start)
    end = min(end_of_month(month), selection.period.end)
    return {"van": start.isoformat(), "tot": end.isoformat()}


def label_link(selection: Selection, group: LabelGroup, **extra: str) -> str:
    """Transactions of one label group (or without label) within the selection."""
    label = group.label
    if label is None:
        return selection.transactions_link(drop=LABEL_KEYS, **{UNLABELED: "1"}, **extra)
    pairs = [pair for pair in selection.filter_pairs if pair[0] not in LABEL_KEYS]
    if group.own_only:
        pairs += [(WITHOUT_LABEL, str(child.id)) for child in label.children]
    narrowed = replace(selection, filter_pairs=pairs)
    return narrowed.transactions_link(**{LABEL: str(label.id)}, **extra)


def sublabels_link(selection: Selection, group: LabelGroup) -> str | None:
    """The same statistics for only this main label, split over its sublabels (or None)."""
    label = group.label
    if label is None or group.own_only or not label.children:
        return None
    pairs = [pair for pair in selection.filter_pairs if pair[0] not in LABEL_KEYS]
    narrowed = replace(selection, filter_pairs=[*pairs, (LABEL, str(label.id))])
    return narrowed.page_link(selection.view)


def labels_month_chart(data: LabelsPerMonth, selection: Selection) -> dict[str, Any]:
    """Stacked bars: one segment per label, the smallest labels together as "other"."""
    shown, folded = split_for_palette(data.rows)
    datasets = label_datasets(shown)
    links = [
        [
            label_link(selection, row.group, **month_bounds(month, selection))
            for month in data.months
        ]
        for row in shown
    ]
    if folded:
        other = [sum(row.values[index] for row in folded) for index in range(len(data.months))]
        datasets.append(bars(OTHER_LABELS, other, OTHER_COLOR))
        links.append(
            [selection.transactions_link(**month_bounds(month, selection)) for month in data.months]
        )
    return chart(
        [format_month(month) for month in data.months], datasets, links=links, layout="stacked"
    )


def split_for_palette(rows: list[LabelMonths]) -> tuple[list[LabelMonths], list[LabelMonths]]:
    """Rows that get their own colour, and the rest (folded into one)."""
    if len(rows) <= PALETTE_SIZE:
        return rows, []
    return rows[: PALETTE_SIZE - 1], rows[PALETTE_SIZE - 1 :]


def label_datasets(rows: list[LabelMonths]) -> list[dict[str, Any]]:
    """Bars per label in palette order."""
    colors = label_colors(rows)
    return [bars(row.name, row.values, color) for row, color in zip(rows, colors, strict=True)]


def label_colors(rows: list[LabelMonths]) -> list[str]:
    """Palette colour per row; "Zonder label" is neutral grey, folded rows are "other"."""
    shown, folded = split_for_palette(rows)
    colors = []
    position = 0
    for row in shown:
        colors.append(NEUTRAL_COLOR if row.label is None else series_color(position))
        position += row.label is not None
    return colors + [OTHER_COLOR] * len(folded)


def distribution_chart(data: Distribution, selection: Selection) -> dict[str, Any]:
    """Horizontal bars of the largest labels."""
    items = data.items[:MAX_DISTRIBUTION_BARS]
    values = [item.value for item in items]
    dataset = bars(MEASURE_NAMES[selection.measure], values, measure_color(selection.measure))
    links = [label_link(selection, item.group) for item in items]
    return chart([item.name for item in items], [dataset], links=links, layout="horizontal")


def trend_chart(data: Trend, selection: Selection) -> dict[str, Any]:
    """Amount per month as bars and the moving average as a line."""
    datasets = [
        bars(MEASURE_NAMES[selection.measure], data.values, measure_color(selection.measure)),
        line(f"Gemiddelde over {MOVING_AVERAGE_MONTHS} maanden", data.averages, TEXT_COLOR),
    ]
    links = [selection.transactions_link(**month_bounds(month, selection)) for month in data.months]
    return chart([format_month(month) for month in data.months], datasets, links=links)


def year_chart(years: list[YearValues], selection: Selection) -> dict[str, Any]:
    """One line per year over the calendar months; the newest year gets the first colour."""
    newest = len(years) - 1
    datasets = [
        line(str(row.year), list(row.values), series_color(newest - position))
        for position, row in enumerate(years)
    ]
    links = [
        [full_month_link(selection, row.year, month) for month in range(1, 13)] for row in years
    ]
    return chart(list(MONTH_ABBREVIATIONS), datasets, links=links)


def full_month_link(selection: Selection, year: int, month: int) -> str:
    """Transactions of one whole calendar month."""
    start = date(year, month, 1)
    return selection.transactions_link(van=start.isoformat(), tot=end_of_month(start).isoformat())


def weekday_chart(days: list[WeekdayTotal], selection: Selection) -> dict[str, Any]:
    """Total per weekday."""
    measure = selection.measure
    dataset = bars(MEASURE_NAMES[measure], [day.total for day in days], measure_color(measure))
    links = [weekday_link(day.weekday, selection) for day in days]
    return chart(list(WEEKDAY_ABBREVIATIONS), [dataset], links=links)


def weekday_link(weekday: int, selection: Selection) -> str:
    """Transactions on one weekday in the measured direction."""
    extra = {WEEKDAY: str(weekday), DIRECTION: DIRECTION_VALUES[selection.measure]}
    return selection.transactions_link(**extra)


def histogram_chart(bins: list[AmountBin], selection: Selection) -> dict[str, Any]:
    """Number of transactions per amount range."""
    measure = selection.measure
    dataset = bars("Aantal transacties", [item.count for item in bins], measure_color(measure))
    links = [bin_link(item, selection) for item in bins]
    return chart(
        [bin_label(item) for item in bins], [dataset], links=links, unit="count", layout="histogram"
    )


def bin_link(item: AmountBin, selection: Selection) -> str:
    """Transactions in the amount range and direction."""
    extra = {
        AMOUNT_MIN: format_plain_amount(item.low),
        DIRECTION: DIRECTION_VALUES[selection.measure],
    }
    if item.high is not None:
        extra[AMOUNT_MAX] = format_plain_amount(item.high - 1)
    return selection.transactions_link(**extra)


def bin_label(item: AmountBin) -> str:
    """For example "€ 10 tot 25" or "€ 2.500 en meer"."""
    low = whole_euros(item.low)
    if item.high is None:
        return f"€ {low} en meer"
    return f"€ {low} tot {whole_euros(item.high)}"


def whole_euros(cents: int) -> str:
    """Whole euros with a thousands dot, for example "2.500"."""
    return group_thousands(cents // CENTS_PER_EURO)
