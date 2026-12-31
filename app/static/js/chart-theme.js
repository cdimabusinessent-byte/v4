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

  function setChartState(status, kind, message, onRetry) {
    if (!status) return;
    status.className = "chart-state chart-state--" + kind;
    status.setAttribute("role", kind === "error" ? "alert" : "status");
    const icon = kind === "loading" ? '<span class="chart-state__spinner" aria-hidden="true"></span>'
      : kind === "error" ? '<span class="chart-state__icon chart-state__icon--error" aria-hidden="true">!</span>'
      : kind === "empty" ? '<span class="chart-state__icon" aria-hidden="true">∅</span>' : "";
    const retry = kind === "error" ? '<button class="btn btn--sm" type="button" data-chart-retry>Retry</button>' : "";
    status.innerHTML = icon + '<span class="chart-state__text"></span>' + retry;
    status.querySelector(".chart-state__text").textContent = message;
    const retryButton = status.querySelector("[data-chart-retry]");
    if (retryButton && onRetry) retryButton.addEventListener("click", onRetry);
  }

  const FVG_KEY = "beacon-show-fvg";
  const VOLUME_KEY = "beacon-show-volume";
  function fvgEnabled() {
    try { return localStorage.getItem(FVG_KEY) !== "0"; } catch (e) { return true; }
  }
  function volumeEnabled() {
    try { return localStorage.getItem(VOLUME_KEY) !== "0"; } catch (e) { return true; }
  }
  function syncOverlayControls() {
    document.querySelectorAll("[data-chart-toggle]").forEach((box) => {
      if (box.dataset.chartToggle === "fvg") box.checked = fvgEnabled();
      if (box.dataset.chartToggle === "volume") box.checked = volumeEnabled();
    });
    document.querySelectorAll("[data-overlay-toggle='fvg']").forEach((button) => {
      const enabled = fvgEnabled();
      button.classList.toggle("is-active", enabled);
      button.setAttribute("aria-pressed", enabled ? "true" : "false");
    });
  }
  function setFvgEnabled(value) {
    try { localStorage.setItem(FVG_KEY, value ? "1" : "0"); } catch (e) {}
    syncOverlayControls();
  }
  function setVolumeEnabled(value) {
    try { localStorage.setItem(VOLUME_KEY, value ? "1" : "0"); } catch (e) {}
    syncOverlayControls();
  }
  function redrawFvg() {
    const container = document.getElementById("price-chart");
    if (container && container._fvgRedraw) container._fvgRedraw();
  }
  function toggleFvg() {
    const next = !fvgEnabled();
    setFvgEnabled(next);
    redrawFvg();
    return next;
  }

  function drawFVGOverlay(container, chart, series, candles, overlays) {
    let canvas = container.querySelector("canvas.fvg-overlay");
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.className = "fvg-overlay";
      Object.assign(canvas.style, { position: "absolute", inset: "0", width: "100%", height: "100%", pointerEvents: "none", zIndex: "3" });
      container.style.position = "relative";
      container.appendChild(canvas);
    }
    const rect = container.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.floor(rect.width * dpr));
    canvas.height = Math.max(1, Math.floor(rect.height * dpr));
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);
    if (!fvgEnabled()) return;
    const zones = (overlays && Array.isArray(overlays.fvg)) ? overlays.fvg : [];
    const visible = chart.timeScale().getVisibleRange();
    const rightTime = visible && visible.to ? visible.to : candles[candles.length - 1].time;
    let x2 = chart.timeScale().timeToCoordinate(rightTime);
    if (x2 == null) x2 = container.getBoundingClientRect().width;
    for (const fvg of zones.slice(-20)) {
      const x1 = chart.timeScale().timeToCoordinate(candles[fvg.at].time);
      const yTop = series.priceToCoordinate(fvg.top);
      const yBottom = series.priceToCoordinate(fvg.bottom);
      if (x1 == null || yTop == null || yBottom == null) continue;
      const left = Math.min(x1, x2);
      const color = fvg.bull ? "79,218,162" : "255,128,128";
      ctx.fillStyle = "rgba(" + color + ",0.18)";
      ctx.strokeStyle = "rgba(" + color + ",0.55)";
      const top = Math.min(yTop, yBottom);
      const height = Math.abs(yTop - yBottom);
      ctx.fillRect(left, top, Math.abs(x2 - x1), height);
      ctx.strokeRect(left, top, Math.abs(x2 - x1), height);
    }
  }

  function renderChart(container, status, candles, overlays) {
    if (!window.LightweightCharts) {
      setChartState(status, "error", "Chart library failed to load.");
      return null;
    }
    if (!candles || !candles.length) {
      setChartState(status, "empty", "No candle data available for this pair and timeframe.");
      return null;
    }
    container.innerHTML = "";
    if (container._chartSizeObs) { try { container._chartSizeObs.disconnect(); } catch (e) {} container._chartSizeObs = null; }
    const chart = window.LightweightCharts.createChart(container, {
      width: Math.max(1, container.clientWidth),
      height: Math.max(1, container.clientHeight),
      layout: { background: { color: "transparent" }, textColor: css("--chart-text") || "#9db0c8" },
      grid: { vertLines: { color: css("--chart-grid") }, horzLines: { color: css("--chart-grid") } },
      rightPriceScale: { borderColor: css("--chart-border") },
      timeScale: { borderColor: css("--chart-border") },
      watermark: { visible: false },
    });
    const syncChartSize = () => {
      const width = container.clientWidth;
      const height = container.clientHeight;
      if (width > 0 && height > 0) {
        chart.applyOptions({ width, height });
        try { chart.timeScale().fitContent(); } catch (e) {}
      }
    };
    syncChartSize();
    if (typeof ResizeObserver === "function") {
      const sizeObserver = new ResizeObserver(syncChartSize);
      sizeObserver.observe(container);
      container._chartSizeObs = sizeObserver;
    }
    // Hide the TradingView attribution logo injected by the free chart build.
    const hideBranding = () => {
      container.querySelectorAll("a, span, div").forEach((el) => {
        const text = (el.textContent || "").trim();
        const href = (el.getAttribute && el.getAttribute("href")) || "";
        if (href.toLowerCase().includes("tradingview") || text === "TradingView" || text.toLowerCase().includes("tradingview")) {
          el.style.display = "none";
          el.style.visibility = "hidden";
        }
      });
    };
    hideBranding();
    window.setTimeout(hideBranding, 100);
    window.setTimeout(hideBranding, 500);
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
    vol.applyOptions({ visible: volumeEnabled() });
    chart.timeScale().fitContent();
    updateTicker(container, candles);
    setChartState(status, "ready", candles.length + " candles loaded.");
    const redraw = () => drawFVGOverlay(container, chart, series, candles, overlays);
    container._fvgRedraw = redraw;
    container._volumeRedraw = () => vol.applyOptions({ visible: volumeEnabled() });
    try { chart.timeScale().subscribeVisibleTimeRangeChange(redraw); } catch (e) {}
    window.setTimeout(redraw, 50);
    if (container._fvgResizeObs) try { container._fvgResizeObs.disconnect(); } catch (e) {}
    const ro = new ResizeObserver(redraw);
    ro.observe(container);
    container._fvgResizeObs = ro;
    return chart;
  }

  function updateTicker(container, candles) {
    const el = document.getElementById("chart-ticker");
    if (!el) return;
    if (!candles || !candles.length) { el.hidden = true; return; }
    const last = candles[candles.length - 1];
    const prev = candles[candles.length - 2] || last;
    const price = Number(last.close);
    const prevClose = Number(prev.close);
    const change = prevClose ? ((price - prevClose) / prevClose) * 100 : 0;
    const dir = change >= 0 ? "up" : "down";
    el.hidden = false;
    el.className = "ticker-strip ticker-strip--" + dir + " is-updated";
    el.innerHTML = "";
    const symbol = document.createElement("span");
    symbol.className = "ticker-strip__symbol";
    symbol.textContent = container.getAttribute("data-symbol") || "";
    const priceEl = document.createElement("span");
    priceEl.className = "ticker-strip__price";
    priceEl.textContent = price.toFixed(5).replace(/0+$/, "").replace(/\.$/, "");
    const changeEl = document.createElement("span");
    changeEl.className = "ticker-strip__change";
    changeEl.textContent = (change >= 0 ? "▲ +" : "▼ ") + change.toFixed(2) + "%";
    el.append(symbol, priceEl, changeEl);
    window.setTimeout(() => el.classList.remove("is-updated"), 600);
  }

  function updateChartIndicators(indicators) {
    const raw = indicators && indicators.rsi != null ? Number(indicators.rsi) : null;
    document.querySelectorAll("[data-chart-rsi]").forEach((node) => {
      node.textContent = "RSI 14: " + (Number.isFinite(raw) ? raw.toFixed(2) : "—");
    });
  }

  function mount(container, status, opts) {
    opts = opts || {};
    const symbol = opts.symbol;
    const interval = opts.interval || null;
    const limit = opts.limit || 200;
    const providerAware = !!opts.providerAware;
    let lastCandles = null;
    let lastOverlays = null;
    let currentChart = null;

    const render = (candles, overlays) => {
      if (currentChart) { try { currentChart.remove(); } catch (e) {} currentChart = null; }
      currentChart = renderChart(container, status, candles, overlays);
    };

    const run = (showLoading) => {
      if (showLoading) setChartState(status, "loading", "Loading chart…");
      const params = new URLSearchParams();
      params.set("symbol", symbol);
      if (interval) params.set("interval", interval);
      params.set("limit", String(limit));
      if (providerAware) params.set("provider_aware", "1");
      fetch("/api/market/candles?" + params.toString())
        .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
        .then((data) => { lastCandles = data.candles || []; lastOverlays = data.overlays || null; updateChartIndicators(data.indicators); render(lastCandles, lastOverlays); })
        .catch((e) => {
          if (lastCandles && lastCandles.length) return;
          setChartState(status, "error", "Could not load chart: " + e.message, () => run(true));
        });
    };

    run(true);

    const observer = new MutationObserver(() => {
      if (lastCandles && lastCandles.length) render(lastCandles);
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

    // Poll for fresh candles so the chart updates as new bars form.
    const pollMs = 30000;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") run(false);
    }, pollMs);

    return { run: run, stop: () => clearInterval(timer) };
  }

  let currentHandle = null;
  let chartObserver = null;
  function autoInit() {
    const container = document.getElementById("price-chart");
    const status = document.getElementById("price-chart-status");
    if (!container || !status) return;
    if (currentHandle && currentHandle.stop) { currentHandle.stop(); currentHandle = null; }
    if (chartObserver) { chartObserver.disconnect(); chartObserver = null; }
    const symbol = container.getAttribute("data-symbol");
    const interval = container.getAttribute("data-interval") || null;
    const providerAware = container.getAttribute("data-provider-aware") === "true";
    if (!symbol) {
      setChartState(status, "empty", "No market data symbol configured for this account.");
      return;
    }
    setChartState(status, "loading", "Loading chart…");
    const startMount = () => {
      currentHandle = mount(container, status, { symbol: symbol, interval: interval, limit: 200, providerAware: providerAware });
    };
    // Phase 4: do not fetch candles or build the chart until it is near the viewport.
    if (typeof IntersectionObserver === "undefined") { startMount(); return; }
    chartObserver = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      if (chartObserver) { chartObserver.disconnect(); chartObserver = null; }
      startMount();
    }, { rootMargin: "200px 0px" });
    chartObserver.observe(container);
  }

  // Accessible pair combobox: filters the listbox as the user types and works
  // without native select APIs that some browsers do not support.
  function wireCombobox(box) {
    const hidden = box.querySelector('input[type="hidden"]');
    const input = box.querySelector(".combobox__input");
    const list = box.querySelector('[role="listbox"]');
    if (!hidden || !input || !list) return;
    const options = Array.from(list.querySelectorAll('[role="option"]'));
    let activeIndex = -1;
    let visible = options.slice();
    const pinTop = (values) => {
      values.slice().reverse().forEach((val) => {
        const opt = options.find((o) => o.dataset.value === val);
        if (opt) list.insertBefore(opt, list.firstChild);
      });
      // Keep keyboard order matched to the visual order.
      options.length = 0;
      Array.from(list.querySelectorAll('[role="option"]')).forEach((o) => options.push(o));
      visible = options.slice();
    };
    // Recently chosen pairs and pinned favourites go to the top of the list.
    try {
      const recent = JSON.parse(window.localStorage.getItem("beacon-recent-pairs") || "[]");
      if (Array.isArray(recent)) pinTop(recent);
    } catch (e) {}
    fetch("/api/tenant/favorite-symbols", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data || !Array.isArray(data.symbols)) return;
        pinTop(data.symbols);
        data.symbols.forEach((val) => {
          const opt = options.find((o) => o.dataset.value === val);
          if (opt && opt.textContent.indexOf("★") !== 0) opt.textContent = "★ " + opt.textContent;
        });
      })
      .catch(() => {});

    const close = () => {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      activeIndex = -1;
    };
    const open = () => {
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
    };
    const setActive = (idx) => {
      visible.forEach((opt) => opt.classList.remove("is-active"));
      activeIndex = idx;
      if (idx >= 0 && visible[idx]) {
        const opt = visible[idx];
        opt.classList.add("is-active");
        input.setAttribute("aria-activedescendant", opt.id);
        opt.scrollIntoView({ block: "nearest" });
      }
    };
    const filter = (q) => {
      const needle = (q || "").trim().toLowerCase();
      visible = options.filter((opt) => !needle || opt.dataset.value.toLowerCase().includes(needle));
      options.forEach((opt) => { opt.hidden = !visible.includes(opt); });
      setActive(visible.length ? 0 : -1);
    };
    const choose = (opt) => {
      if (!opt) return;
      hidden.value = opt.dataset.value;
      input.value = opt.dataset.value;
      options.forEach((o) => o.setAttribute("aria-selected", String(o === opt)));
      try {
        const recent = JSON.parse(window.localStorage.getItem("beacon-recent-pairs") || "[]");
        const next = [opt.dataset.value, ...recent.filter((v) => v !== opt.dataset.value)].slice(0, 6);
        window.localStorage.setItem("beacon-recent-pairs", JSON.stringify(next));
      } catch (e) {}
      close();
      hidden.dispatchEvent(new Event("change", { bubbles: true }));
    };

    input.addEventListener("input", () => {
      filter(input.value);
      open();
    });
    input.addEventListener("focus", () => {
      filter("");
      open();
    });
    input.addEventListener("click", () => {
      if (list.hidden) { filter(""); open(); }
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (list.hidden) { filter(""); open(); return; }
        setActive(Math.min(activeIndex + 1, visible.length - 1));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setActive(Math.max(activeIndex - 1, 0));
      } else if (e.key === "Enter") {
        if (!list.hidden && activeIndex >= 0) { e.preventDefault(); choose(visible[activeIndex]); }
      } else if (e.key === "Escape") {
        close();
        input.value = hidden.value;
      }
    });
    input.addEventListener("blur", () => {
      window.setTimeout(() => {
        if (!box.contains(document.activeElement)) { close(); input.value = hidden.value; }
      }, 120);
    });
    list.addEventListener("mousedown", (e) => e.preventDefault());
    list.addEventListener("click", (e) => {
      const opt = e.target.closest('[role="option"]');
      if (opt) choose(opt);
    });
  }

  // Wire pair combobox and timeframe select (Market Intelligence + Signal) so
  // the chart re-renders for the chosen symbol without a page reload.
  function wireSelectors() {
    document.querySelectorAll("[data-combobox]").forEach(wireCombobox);
    const container = document.getElementById("price-chart");
    if (!container) return;
    const symbolInput = document.getElementById("market-chart-symbol") || document.getElementById("signal-pair");
    const tfSelect = document.getElementById("market-chart-timeframe") || document.getElementById("signal-timeframe");
    const onChange = () => {
      if (symbolInput) container.setAttribute("data-symbol", symbolInput.value);
      if (tfSelect) container.setAttribute("data-interval", tfSelect.value);
      // Only the default public fallback symbol needs per-provider mapping.
      const fallbackSymbol = container.getAttribute("data-fallback-symbol") || "BTCUSDT";
      container.setAttribute("data-provider-aware", symbolInput && symbolInput.value === fallbackSymbol ? "true" : "false");
      const subtitle = document.getElementById("market-chart-subtitle");
      if (subtitle && symbolInput) {
        subtitle.textContent = symbolInput.value + " · " + (tfSelect ? tfSelect.value.toUpperCase() : "") + " candles";
      }
      // Keep the URL query string in sync so a reload keeps the choice.
      if (symbolInput) {
        const params = new URLSearchParams(window.location.search);
        params.set("symbol", symbolInput.value);
        if (tfSelect) params.set("timeframe", tfSelect.value);
        window.history.replaceState(null, "", window.location.pathname + "?" + params.toString());
      }
      autoInit();
    };
    if (symbolInput) symbolInput.addEventListener("change", onChange);
    if (tfSelect) tfSelect.addEventListener("change", onChange);
  }
  function wireOverlaySheet() {
    const sheet = document.getElementById("chart-overlay-sheet");
    if (!sheet) return;
    const openButton = document.querySelector("[data-chart-sheet-open]");
    let returnFocus = null;
    const focusableIn = (container) => [...container.querySelectorAll(
      "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])"
    )].filter((node) => node.offsetParent !== null || node === document.activeElement);
    const setInertAround = (inert) => {
      let node = sheet;
      while (node && node.parentElement) {
        const parent = node.parentElement;
        Array.from(parent.children).forEach((sib) => {
          if (sib !== node) {
            if (inert) sib.setAttribute("inert", "");
            else sib.removeAttribute("inert");
          }
        });
        if (parent === document.body) break;
        node = parent;
      }
    };
    const trapTab = (event) => {
      if (event.key !== "Tab" || sheet.hidden) return;
      const focusable = focusableIn(sheet);
      if (!focusable.length) { event.preventDefault(); return; }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    const setOpen = (open) => {
      if (open) returnFocus = document.activeElement;
      sheet.hidden = !open;
      if (openButton) openButton.setAttribute("aria-expanded", open ? "true" : "false");
      document.body.classList.toggle("sheet-open", open);
      setInertAround(open);
      if (open) {
        const first = focusableIn(sheet)[0];
        if (first) first.focus();
      } else {
        const target = returnFocus && document.contains(returnFocus) ? returnFocus : openButton;
        if (target) target.focus();
        returnFocus = null;
      }
    };
    if (openButton) openButton.addEventListener("click", () => setOpen(true));
    sheet.querySelectorAll("[data-chart-sheet-close]").forEach((node) => {
      node.addEventListener("click", () => setOpen(false));
    });
    sheet.addEventListener("click", (event) => { if (event.target === sheet) setOpen(false); });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !sheet.hidden) { event.preventDefault(); setOpen(false); return; }
      if (!sheet.hidden) trapTab(event);
    });
    sheet.querySelectorAll("[data-chart-toggle]").forEach((box) => {
      box.addEventListener("change", () => {
        const kind = box.dataset.chartToggle;
        if (kind === "fvg") {
          setFvgEnabled(box.checked);
          redrawFvg();
        } else if (kind === "volume") {
          setVolumeEnabled(box.checked);
          const container = document.getElementById("price-chart");
          if (container && container._volumeRedraw) container._volumeRedraw();
        }
      });
    });
    document.querySelectorAll("[data-overlay-toggle='fvg']").forEach((button) => {
      button.addEventListener("click", toggleFvg);
    });
    syncOverlayControls();
  }

  window.BeaconChart = {
    fvgEnabled: fvgEnabled,
    setFvgEnabled: setFvgEnabled,
    volumeEnabled: volumeEnabled,
    setVolumeEnabled: setVolumeEnabled,
    syncOverlayControls: syncOverlayControls,
    toggleFvg: toggleFvg,
  };
  function start() { wireOverlaySheet(); autoInit(); wireSelectors(); }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
