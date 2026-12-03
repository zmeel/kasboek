// Draws the overview charts with Chart.js. The data comes from <script type="application/json">
// blocks on the page; amounts are integer cents. Colours come from the CSS tokens, so the
// charts follow the light/dark theme and are redrawn when it changes.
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

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function readData(id) {
    const element = document.getElementById(id);
    return element ? JSON.parse(element.textContent) : null;
  }

  function euro(cents) {
    return euroFormat.format(cents / CENTS_PER_EURO);
  }

  function euroCompact(cents) {
    return compactFormat.format(cents / CENTS_PER_EURO);
  }

  function tooltipLabel(context) {
    return `${context.dataset.label}: ${euro(context.parsed.y)}`;
  }

  function legendOptions() {
    return {
      position: "top",
      align: "start",
      labels: {
        color: cssVar("--text"),
        usePointStyle: true,
        boxWidth: 8,
        boxHeight: 8,
        sort: (first, second) => first.datasetIndex - second.datasetIndex,
      },
    };
  }

  function axisOptions() {
    const ticks = cssVar("--muted");
    const grid = cssVar("--border");
    return {
      x: { grid: { display: false }, border: { color: grid }, ticks: { color: ticks } },
      y: {
        grid: { color: grid },
        border: { display: false },
        ticks: { color: ticks, callback: (value) => euroCompact(value) },
      },
    };
  }

  function baseOptions() {
    return {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: legendOptions(),
        tooltip: {
          filter: (item) => item.parsed.y !== null,
          callbacks: { label: tooltipLabel },
        },
      },
      scales: axisOptions(),
    };
  }

  function barDataset(label, values, color) {
    return {
      type: "bar",
      label: label,
      data: values,
      backgroundColor: color,
      borderRadius: 4,
      borderSkipped: "start",
      maxBarThickness: 24,
      order: 2,
    };
  }

  function lineDataset(label, values, color) {
    const pointRadius = values.length > MANY_POINTS ? 0 : 4;
    return {
      type: "line",
      label: label,
      data: values,
      borderColor: color,
      backgroundColor: color,
      borderWidth: 2,
      pointRadius: pointRadius,
      pointHoverRadius: 5,
      pointBorderColor: cssVar("--surface"),
      pointBorderWidth: 2,
      spanGaps: false,
      order: 1,
    };
  }

  function linkOnClick(links) {
    return {
      onClick: (event, elements) => {
        if (elements.length) window.location.href = links[elements[0].index];
      },
      onHover: (event, elements) => {
        event.native.target.style.cursor = elements.length ? "pointer" : "default";
      },
    };
  }

  function monthlyChart(canvas, data) {
    const datasets = [
      barDataset("Inkomsten", data.income, cssVar("--series-1")),
      barDataset("Uitgaven", data.expenses, cssVar("--series-2")),
      lineDataset("Netto", data.net, cssVar("--text")),
    ];
    const options = Object.assign(baseOptions(), linkOnClick(data.links));
    return new Chart(canvas, { type: "bar", data: { labels: data.labels, datasets }, options });
  }

  function wealthChart(canvas, data) {
    const accounts = data.lines.map((line, index) =>
      lineDataset(line.name, line.values, cssVar(`--series-${index + 1}`)),
    );
    const total = lineDataset("Totaal", data.total, cssVar("--text"));
    accounts.forEach((dataset) => (dataset.pointRadius = 0));
    total.pointRadius = 0;
    const datasets = [total, ...accounts];
    return new Chart(canvas, { type: "line", data: { labels: data.labels, datasets }, options: baseOptions() });
  }

  function draw(canvasId, dataId, makeChart) {
    const canvas = document.getElementById(canvasId);
    const data = readData(dataId);
    if (canvas && data) drawn.push(makeChart(canvas, data));
  }

  function drawAll() {
    drawn.splice(0).forEach((chart) => chart.destroy());
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    draw("monthly-chart", "monthly-data", monthlyChart);
    draw("wealth-chart", "wealth-data", wealthChart);
  }

  document.addEventListener("DOMContentLoaded", drawAll);
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", drawAll);
})();
