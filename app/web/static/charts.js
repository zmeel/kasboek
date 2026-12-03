// Draws every <canvas data-chart="ID"> with Chart.js, from the JSON in <script id="ID">.
// The JSON (made by app/web/charts.py) holds labels, datasets, optional links and a layout:
// "grouped", "stacked", "horizontal" or "histogram". Amounts are integer cents; colours are
// CSS token names, so the charts follow the light/dark theme and are redrawn when it changes.
(function () {
  "use strict";

  const CENTS_PER_EURO = 100;
  const MANY_POINTS = 24;
  const drawn = [];
  const euroFormat = new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" });
  const compactFormat = new Intl.NumberFormat("nl-NL", {
    style: "currency",
    currency: "EUR",
    notation: "compact",
    maximumFractionDigits: 1,
  });
  const countFormat = new Intl.NumberFormat("nl-NL");

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();
  }

  function readData(id) {
    const element = document.getElementById(id);
    return element ? JSON.parse(element.textContent) : null;
  }

  function formatValue(value, unit, compact) {
    if (unit === "count") return countFormat.format(value);
    return (compact ? compactFormat : euroFormat).format(value / CENTS_PER_EURO);
  }

  function valueAxis(spec) {
    return spec.layout === "horizontal" ? "x" : "y";
  }

  function legendOptions(spec) {
    return {
      display: spec.datasets.length > 1,
      position: "top",
      align: "start",
      labels: {
        color: cssVar("text"),
        usePointStyle: true,
        boxWidth: 8,
        boxHeight: 8,
        sort: (first, second) => first.datasetIndex - second.datasetIndex,
      },
    };
  }

  function tooltipOptions(spec) {
    const axis = valueAxis(spec);
    return {
      filter: (item) => item.parsed[axis] !== null,
      callbacks: {
        label: (context) => `${context.dataset.label}: ${formatValue(context.parsed[axis], spec.unit, false)}`,
      },
    };
  }

  function scaleOptions(spec) {
    const ticks = cssVar("muted");
    const grid = cssVar("border");
    const stacked = spec.layout === "stacked";
    const category = { stacked, grid: { display: false }, border: { color: grid }, ticks: { color: ticks } };
    const values = {
      stacked,
      grid: { color: grid },
      border: { display: false },
      ticks: { color: ticks, callback: (value) => formatValue(value, spec.unit, true) },
    };
    return valueAxis(spec) === "x" ? { x: values, y: category } : { x: category, y: values };
  }

  function chartOptions(spec) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      indexAxis: spec.layout === "horizontal" ? "y" : "x",
      interaction: { mode: "index", intersect: false, axis: spec.layout === "horizontal" ? "y" : "x" },
      plugins: { legend: legendOptions(spec), tooltip: tooltipOptions(spec) },
      scales: scaleOptions(spec),
    };
  }

  function barDataset(spec, dataset) {
    const config = {
      type: "bar",
      label: dataset.name,
      data: dataset.values,
      backgroundColor: cssVar(dataset.color),
      borderRadius: spec.layout === "stacked" ? 0 : 4,
      borderSkipped: "start",
      maxBarThickness: 24,
      order: 2,
    };
    if (spec.layout === "histogram") Object.assign(config, touchingBars());
    if (spec.layout === "stacked") Object.assign(config, stackedSegment());
    return config;
  }

  function touchingBars() {
    return {
      barPercentage: 1,
      categoryPercentage: 1,
      maxBarThickness: undefined,
      borderColor: cssVar("surface"),
      borderWidth: { left: 1, right: 1, top: 0, bottom: 0 },
    };
  }

  function stackedSegment() {
    return { borderColor: cssVar("surface"), borderWidth: { top: 2, bottom: 0, left: 0, right: 0 } };
  }

  function lineDataset(dataset) {
    const color = cssVar(dataset.color);
    const showPoints = dataset.points && dataset.values.length <= MANY_POINTS;
    return {
      type: "line",
      label: dataset.name,
      data: dataset.values,
      borderColor: color,
      backgroundColor: color,
      borderWidth: 2,
      pointRadius: showPoints ? 4 : 0,
      pointHoverRadius: 5,
      pointBorderColor: cssVar("surface"),
      pointBorderWidth: 2,
      spanGaps: false,
      order: 1,
    };
  }

  function linkAt(links, element) {
    const perDataset = Array.isArray(links[0]);
    return perDataset ? links[element.datasetIndex][element.index] : links[element.index];
  }

  function clickedElement(chart, event, elements) {
    const exact = chart.getElementsAtEventForMode(event, "nearest", { intersect: true }, false);
    return exact.length ? exact[0] : elements[0];
  }

  function linkHandlers(links) {
    return {
      onClick: (event, elements, chart) => {
        const element = clickedElement(chart, event, elements);
        if (element) window.location.href = linkAt(links, element);
      },
      onHover: (event, elements) => {
        event.native.target.style.cursor = elements.length ? "pointer" : "default";
      },
    };
  }

  function buildChart(canvas, spec) {
    const datasets = spec.datasets.map((dataset) =>
      dataset.kind === "line" ? lineDataset(dataset) : barDataset(spec, dataset),
    );
    const options = chartOptions(spec);
    if (spec.links) Object.assign(options, linkHandlers(spec.links));
    return new Chart(canvas, { type: "bar", data: { labels: spec.labels, datasets }, options });
  }

  function drawAll() {
    drawn.splice(0).forEach((chart) => chart.destroy());
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    document.querySelectorAll("canvas[data-chart]").forEach((canvas) => {
      const spec = readData(canvas.dataset.chart);
      if (spec) drawn.push(buildChart(canvas, spec));
    });
  }

  document.addEventListener("DOMContentLoaded", drawAll);
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", drawAll);
})();
