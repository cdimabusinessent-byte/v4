/* Shared watchlist helper for Command Center, Market Intelligence and Signal
   Dashboard. It fills the watchlist rows in one batch request to the existing
   market candles batch endpoint and filters the list. Presentation only: it
   never sends a write and never invents a value. Rows show a loading state.
   A failed or empty read shows "Load failed" with Retry or "No data". */
(() => {
  "use strict";

  const BATCH_LIMIT = 16;

  const formatPrice = (value) => {
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    return Math.abs(number) < 100 ? number.toFixed(5) : number.toFixed(2);
  };

  const sparkline = (closes) => {
    const points = closes
      .filter((value) => Number.isFinite(Number(value)))
      .map(Number);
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

  const rowParts = (row) => ({
    price: row.querySelector(".watch-row__price"),
    change: row.querySelector(".watch-row__change"),
    spark: row.querySelector(".watch-row__spark"),
  });

  const quote = (candles) => {
    if (!Array.isArray(candles) || candles.length < 2) return null;
    const last = Number(candles[candles.length - 1].close);
    const prev = Number(candles[candles.length - 2].close);
    return { last, change: prev ? ((last - prev) / prev) * 100 : 0 };
  };

  const changeText = (change) => (change >= 0 ? "+" : "") + change.toFixed(2) + "%";

  const setRowState = (row, state, text) => {
    row.classList.remove("is-loading", "is-no-data", "is-error");
    row.classList.add(state);
    const { price, change, spark } = rowParts(row);
    if (price) price.textContent = text;
    if (change) {
      change.textContent = "—";
      change.classList.remove("is-up", "is-down");
    }
    if (spark) spark.replaceChildren();
  };

  const markLoading = (row) => setRowState(row, "is-loading", "Loading…");

  const markNoData = (row, failed) => {
    setRowState(row, "is-no-data", failed ? "Load failed" : "No data");
    if (failed) row.classList.add("is-error");
  };

  const fillRow = (row, candles, failed) => {
    const value = quote(candles);
    if (!value) {
      markNoData(row, failed);
      return;
    }
    row.classList.remove("is-no-data", "is-error", "is-loading");
    const { price, change, spark } = rowParts(row);
    if (price) price.textContent = formatPrice(value.last);
    if (change) {
      change.textContent = changeText(value.change);
      change.classList.toggle("is-up", value.change >= 0);
      change.classList.toggle("is-down", value.change < 0);
    }
    if (spark) {
      const svg = sparkline(candles.map((candle) => candle.close));
      if (svg) spark.replaceChildren(svg);
    }
  };

  const updateMobileQuote = (results) => {
    const symbolNode = document.querySelector("[data-mobile-quote-symbol]");
    const priceNode = document.querySelector("[data-mobile-quote-price]");
    const changeNode = document.querySelector("[data-mobile-quote-change]");
    if (!symbolNode || !priceNode || !changeNode) return;
    const value = quote(results[symbolNode.textContent.trim()]);
    if (!value) return;
    priceNode.textContent = formatPrice(value.last);
    changeNode.textContent = changeText(value.change);
    changeNode.classList.toggle("is-up", value.change >= 0);
    changeNode.classList.toggle("is-down", value.change < 0);
  };

  const showWatchStatus = (message) => {
    let node = document.querySelector("[data-watch-status]");
    if (!node) {
      const panel = document.querySelector(".watchlist");
      if (!panel) return;
      node = document.createElement("p");
      node.className = "watch-status";
      node.dataset.watchStatus = "";
      node.setAttribute("role", "status");
      node.setAttribute("aria-live", "polite");
      const search = panel.querySelector(".watchlist-search");
      if (search && search.parentElement) search.insertAdjacentElement("afterend", node);
      else panel.prepend(node);
    }
    node.replaceChildren();
    node.hidden = !message;
    if (!message) return;
    node.append(document.createTextNode(message + " "));
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn btn--sm";
    retry.textContent = "Retry";
    retry.addEventListener("click", () => void hydrateWatchlist());
    node.append(retry);
  };

  const hydrateGroup = async (interval, rows) => {
    if (!window.BeaconApi) {
      rows.forEach((row) => markNoData(row, true));
      return false;
    }
    const symbols = [...new Set(rows.map((row) => row.dataset.watchSymbol).filter(Boolean))];
    if (!symbols.length) return true;
    rows.forEach(markLoading);
    const params = new URLSearchParams();
    params.set("symbols", symbols.join(","));
    params.set("interval", interval);
    params.set("limit", String(BATCH_LIMIT));
    // Ask for each pair by name on every provider, as the chart does.
    params.set("provider_aware", "1");
    let results = {};
    let failed = false;
    try {
      const answer = await window.BeaconApi.request("/api/market/candles-batch?" + params.toString());
      results = answer && typeof answer.results === "object" && answer.results ? answer.results : {};
    } catch {
      results = {};
      failed = true;
    }
    rows.forEach((row) => fillRow(row, results[row.dataset.watchSymbol], failed));
    updateMobileQuote(results);
    return !failed;
  };

  const isRowVisible = (row) => {
    const rect = row.getBoundingClientRect();
    return rect.top < window.innerHeight + 120 && rect.bottom > -120;
  };

  const hydrateRows = async (rows) => {
    const unique = [...new Set(rows)].filter((row) => row && row.dataset && row.dataset.watchSymbol && !row.dataset.hydrated);
    if (!unique.length) return;
    unique.forEach((row) => { row.dataset.hydrated = "1"; });
    const groups = new Map();
    unique.forEach((row) => {
      const interval = row.dataset.watchInterval || "1h";
      if (!groups.has(interval)) groups.set(interval, []);
      groups.get(interval).push(row);
    });
    const outcomes = await Promise.all(
      [...groups.entries()].map(([interval, groupRows]) => hydrateGroup(interval, groupRows))
    );
    const failed = outcomes.some((ok) => !ok);
    if (failed) showWatchStatus("Some quotes could not load.");
    applyWatchFilter();
  };

  const hydrateWatchlist = async () => {
    const rows = [...document.querySelectorAll("[data-watch-symbol]")];
    if (!rows.length) return;
    const list = document.querySelector(".watchlist-list");
    if (list) list.setAttribute("aria-busy", "true");
    const selected = rows.filter((row) => row.getAttribute("aria-current") === "true");
    const visible = rows.filter(isRowVisible);
    await hydrateRows([...selected, ...visible]);
    if (list) list.removeAttribute("aria-busy");
    applyWatchFilter();
  };

  // Lazy-load the remaining watchlist rows when they scroll into view.
  const watchObserver = new IntersectionObserver(
    (entries) => {
      const rows = entries.filter((entry) => entry.isIntersecting).map((entry) => entry.target);
      if (rows.length) void hydrateRows(rows);
    },
    { rootMargin: "120px" }
  );

  const applyWatchFilter = () => {
    const input = document.querySelector("[data-watchlist-filter]");
    const needle = input ? input.value.trim().toLowerCase() : "";
    const rows = [...document.querySelectorAll("[data-watch-symbol]")];
    let visible = 0;
    rows.forEach((row) => {
      row.hidden = Boolean(needle) && !(row.dataset.watchSymbol || "").toLowerCase().includes(needle);
      if (!row.hidden) visible += 1;
    });
    let empty = document.querySelector("[data-watch-empty]");
    if (!empty) {
      const list = document.querySelector(".watchlist-list");
      if (!list || !list.parentElement) return;
      empty = document.createElement("p");
      empty.className = "watch-empty";
      empty.dataset.watchEmpty = "";
      empty.hidden = true;
      empty.textContent = "No pairs match this filter.";
      list.insertAdjacentElement("afterend", empty);
    }
    empty.hidden = !(needle && rows.length > 0 && visible === 0);
  };

  const wireWatchlistFilter = () => {
    const input = document.querySelector("[data-watchlist-filter]");
    if (!input) return;
    input.addEventListener("input", applyWatchFilter);
    applyWatchFilter();
  };

  const start = () => {
    wireWatchlistFilter();
    void hydrateWatchlist();
    document.querySelectorAll("[data-watch-symbol]").forEach((row) => watchObserver.observe(row));
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
