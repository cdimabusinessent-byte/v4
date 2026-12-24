/* Command Center terminal shell: dock tabs and a small watchlist feed.
   The watchlist reads candles from the same market data endpoint as the chart.
   It never creates a trade and never invents a value: an empty or failed read
   shows a clear "No data" state. */
(() => {
  "use strict";

  const formatPrice = (value) => {
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    return Math.abs(number) < 100 ? number.toFixed(5) : number.toFixed(2);
  };

  const sparkline = (closes) => {
    const points = closes.filter((value) => Number.isFinite(Number(value))).map(Number);
    if (points.length < 2) return null;
    const width = 100;
    const height = 20;
    const min = Math.min(...points);
    const max = Math.max(...points);
    const span = max - min || 1;
    const step = width / (points.length - 1);
    const path = points
      .map((value, index) => `${index === 0 ? "M" : "L"}${(index * step).toFixed(1)} ${(height - ((value - min) / span) * height).toFixed(1)}`)
      .join(" ");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    const polyline = document.createElementNS("http://www.w3.org/2000/svg", "path");
    polyline.setAttribute("d", path);
    polyline.setAttribute("fill", "none");
    polyline.setAttribute("stroke", "currentColor");
    polyline.setAttribute("stroke-width", "1.5");
    polyline.setAttribute("stroke-linejoin", "round");
    polyline.setAttribute("stroke-linecap", "round");
    svg.appendChild(polyline);
    return svg;
  };

  const wireDock = () => {
    const dock = document.querySelector("[data-dock]");
    if (!dock) return;
    const tabs = [...dock.querySelectorAll("[data-dock-tab]")];
    const panels = [...dock.querySelectorAll("[data-dock-panel]")];
    const select = (name) => {
      tabs.forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.dockTab === name)));
      panels.forEach((panel) => { panel.hidden = panel.dataset.dockPanel !== name; });
    };
    tabs.forEach((tab) => tab.addEventListener("click", () => select(tab.dataset.dockTab)));
    if (tabs.length) select(tabs[0].dataset.dockTab);
  };

  const markNoData = (row) => {
    row.classList.add("is-no-data");
    const priceNode = row.querySelector(".watch-row__price");
    const changeNode = row.querySelector(".watch-row__change");
    const sparkNode = row.querySelector(".watch-row__spark");
    if (priceNode) priceNode.textContent = "No data";
    if (changeNode) {
      changeNode.textContent = "—";
      changeNode.classList.remove("is-up", "is-down");
    }
    if (sparkNode) sparkNode.replaceChildren();
  };

  const hydrateRow = async (row) => {
    if (!window.BeaconApi) return;
    const params = new URLSearchParams();
    params.set("symbol", row.dataset.watchSymbol);
    params.set("interval", row.dataset.watchInterval || "1h");
    params.set("limit", "16");
    // Ask for this pair by name on each provider, as the chart does.
    params.set("provider_aware", "1");
    let candles = [];
    try {
      const answer = await window.BeaconApi.request("/api/market/candles?" + params.toString());
      candles = Array.isArray(answer.candles) ? answer.candles : [];
    } catch {
      markNoData(row);
      return;
    }
    if (candles.length < 2) {
      markNoData(row);
      return;
    }
    row.classList.remove("is-no-data");
    const last = Number(candles[candles.length - 1].close);
    const prev = Number(candles[candles.length - 2].close);
    const change = prev ? ((last - prev) / prev) * 100 : 0;
    const priceNode = row.querySelector(".watch-row__price");
    const changeNode = row.querySelector(".watch-row__change");
    const sparkNode = row.querySelector(".watch-row__spark");
    if (priceNode) priceNode.textContent = formatPrice(last);
    if (changeNode) {
      changeNode.textContent = (change >= 0 ? "+" : "") + change.toFixed(2) + "%";
      changeNode.classList.toggle("is-up", change >= 0);
      changeNode.classList.toggle("is-down", change < 0);
    }
    if (sparkNode) {
      const svg = sparkline(candles.map((candle) => candle.close));
      if (svg) sparkNode.replaceChildren(svg);
    }
  };

  const hydrateWatchlist = async () => {
    const rows = [...document.querySelectorAll("[data-watch-symbol]")];
    if (!rows.length) return;
    await Promise.all(rows.map(hydrateRow));
  };

  const wireWatchlistFilter = () => {
    const input = document.querySelector("[data-watchlist-filter]");
    if (!input) return;
    input.addEventListener("input", () => {
      const needle = input.value.trim().toLowerCase();
      document.querySelectorAll("[data-watch-symbol]").forEach((row) => {
        row.hidden = Boolean(needle) && !row.dataset.watchSymbol.toLowerCase().includes(needle);
      });
    });
  };

  const start = () => {
    wireDock();
    wireWatchlistFilter();
    void hydrateWatchlist();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
