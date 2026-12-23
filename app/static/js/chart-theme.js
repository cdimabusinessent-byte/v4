/* Shared, theme-aware price chart renderer used by Market Intelligence and
   Signal Dashboard. Keeps the two pages from duplicating chart logic. */
(function () {
  "use strict";

  function css(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function toRgba(hex, alpha) {
    const h = (hex || "").replace("#", "");
    if (h.length !== 6) return hex;
    const r = parseInt(h.slice(0, 2), 16);
    const g = parseInt(h.slice(2, 4), 16);
    const b = parseInt(h.slice(4, 6), 16);
    return "rgba(" + r + "," + g + "," + b + "," + alpha + ")";
  }

  function renderChart(container, status, candles) {
    if (!window.LightweightCharts) {
      status.textContent = "Chart library failed to load.";
      return null;
    }
    if (!candles || !candles.length) {
      status.textContent = "No candle data available.";
      return null;
    }
    container.innerHTML = "";
    const chart = window.LightweightCharts.createChart(container, {
      layout: { background: { color: "transparent" }, textColor: css("--chart-text") || "#9db0c8" },
      grid: { vertLines: { color: css("--chart-grid") }, horzLines: { color: css("--chart-grid") } },
      rightPriceScale: { borderColor: css("--chart-border") },
      timeScale: { borderColor: css("--chart-border") },
    });
    const up = css("--chart-up") || "#4fdaa2";
    const down = css("--chart-down") || "#ff8080";
    const series = chart.addCandlestickSeries({
      upColor: up, downColor: down, borderVisible: false, wickUpColor: up, wickDownColor: down,
    });
    series.setData(candles.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close })));
    const vol = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "" });
    vol.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
    vol.setData(candles.map((c) => ({
      time: c.time, value: c.volume,
      color: c.close >= c.open ? toRgba(up, 0.4) : toRgba(down, 0.4),
    })));
    chart.timeScale().fitContent();
    status.textContent = candles.length + " candles loaded.";
    return chart;
  }

  function mount(container, status, opts) {
    opts = opts || {};
    const symbol = opts.symbol;
    const interval = opts.interval || null;
    const limit = opts.limit || 200;
    const providerAware = !!opts.providerAware;
    let lastCandles = null;
    let currentChart = null;

    const render = (candles) => {
      if (currentChart) { try { currentChart.remove(); } catch (e) {} currentChart = null; }
      currentChart = renderChart(container, status, candles);
    };

    const run = () => {
      const params = new URLSearchParams();
      params.set("symbol", symbol);
      if (interval) params.set("interval", interval);
      params.set("limit", String(limit));
      if (providerAware) params.set("provider_aware", "1");
      fetch("/api/market/candles?" + params.toString())
        .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
        .then((data) => { lastCandles = data.candles || []; render(lastCandles); })
        .catch((e) => { status.textContent = "Could not load chart: " + e.message; });
    };

    run();

    const observer = new MutationObserver(() => {
      if (lastCandles && lastCandles.length) render(lastCandles);
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    // Poll for fresh candles so the chart updates as new bars form.
    const pollMs = 30000;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") run();
    }, pollMs);

    return { run: run, render: render, stop: () => clearInterval(timer) };
  }

  // Self-initialise when the page contains a #price-chart container, so no
  // inline script is needed (keeps the strict CSP working).
  function autoInit() {
    const container = document.getElementById("price-chart");
    const status = document.getElementById("price-chart-status");
    if (!container || !status) return;
    const symbol = container.getAttribute("data-symbol");
    const interval = container.getAttribute("data-interval") || null;
    const providerAware = container.getAttribute("data-provider-aware") === "true";
    if (!symbol) {
      if (status) status.textContent = "No market data symbol configured for this account.";
      return;
    }
    mount(container, status, { symbol: symbol, interval: interval, limit: 200, providerAware: providerAware });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", autoInit);
  } else {
    autoInit();
  }

  window.BeaconChartTheme = { mount: mount };
})();
