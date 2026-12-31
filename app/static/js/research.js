(() => {
  "use strict";

  const form = document.querySelector("#backtest-form");
  const result = document.querySelector("#backtest-result");
  const preview = document.querySelector("#backtest-preview");
  if (!form || !result) return;

  // UI-4: show exactly what will be sent before anything runs.
  const showPreview = () => {
    if (!preview) return;
    const values = new FormData(form);
    const symbol = String(values.get("symbol") || "").trim();
    const describe = (name, fallback) => {
      const raw = String(values.get(name) || "").trim();
      return raw || fallback;
    };
    preview.replaceChildren();
    const heading = document.createElement("h3");
    heading.textContent = "Preview — nothing has run yet";
    preview.append(heading);
    const grid = document.createElement("dl");
    grid.className = "result-grid";
    const rows = [
      ["Symbol", symbol || "—"],
      ["History candles", describe("history_limit", "1000")],
      ["Initial balance", describe("initial_balance", "1000")],
      ["Trade amount", describe("trade_amount", "50")],
      ["Fee override", describe("fee_rate", "none — profile fallback")],
    ];
    for (const [term, value] of rows) {
      const dt = document.createElement("dt");
      dt.textContent = term;
      const dd = document.createElement("dd");
      dd.textContent = value;
      grid.append(dt, dd);
    }
    preview.append(grid);
  };

  form.addEventListener("input", showPreview);
  showPreview();

  const make = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };

  const fmt = (value) => {
    const number = Number(value);
    return Number.isFinite(number) ? number.toFixed(2) : "—";
  };

  const chart = (root, points, color) => {
    if (!root) return;
    root.replaceChildren();
    const seriesPoints = points.filter((point) => point.time && Number.isFinite(point.value));
    if (!seriesPoints.length) {
      root.appendChild(make("p", "muted", "No chart data."));
      return;
    }
    const lib = window.LightweightCharts;
    if (lib && typeof lib.createChart === "function") {
      const created = lib.createChart(root, { height: 220, layout: { background: { color: "transparent" }, textColor: "#9db0c8" } });
      const series = created.addLineSeries({ color, lineWidth: 2 });
      series.setData(seriesPoints);
      created.timeScale().fitContent();
      return;
    }
    root.appendChild(make("p", "muted", "Chart library unavailable. Latest value: " + fmt(seriesPoints[seriesPoints.length - 1].value) + "."));
  };

  const drawdownSeries = (curve) => {
    let peak = null;
    return (curve || []).map((point) => {
      const value = Number(point.equity ?? point.value);
      if (!Number.isFinite(value)) return { time: point.timestamp || point.time, value: null };
      peak = peak === null ? value : Math.max(peak, value);
      const drawdown = peak > 0 ? ((peak - value) / peak) * 100 : 0;
      return { time: String(point.timestamp || point.time || "").replace(" ", "T"), value: Number(drawdown.toFixed(4)) };
    });
  };

  const show = (data) => {
    result.replaceChildren();
    result.classList.add("is-visible");
    result.classList.remove("is-error");

    const headingRow = make("div", "button-row");
    headingRow.appendChild(make("h3", "", "Backtest result"));
    headingRow.appendChild(make("span", "badge badge--info", "Simulated results. Not real trading results."));
    result.append(headingRow);

    const cards = make("div", "grid grid--3");
    const card = (label, value) => {
      const item = make("article", "metric-card");
      item.appendChild(make("div", "eyebrow", label));
      item.appendChild(make("div", "metric-value", value));
      return item;
    };
    cards.appendChild(card("Net P&L", fmt(data.net_pnl)));
    cards.appendChild(card("ROI", fmt(data.roi_pct) + "%"));
    cards.appendChild(card("Win rate", fmt(data.win_rate_pct) + "%"));
    cards.appendChild(card("Max drawdown", fmt(data.max_drawdown_pct) + "%"));
    cards.appendChild(card("Completed trades", String(data.completed_trades ?? 0)));
    cards.appendChild(card("Ending equity", fmt(data.ending_equity)));
    result.append(cards);

    const charts = make("div", "grid grid--2");
    const equityRoot = make("div", "price-chart");
    equityRoot.style.height = "220px";
    const equityPanel = make("div", "stack");
    equityPanel.appendChild(make("h4", "panel-title", "Equity curve"));
    equityPanel.appendChild(equityRoot);
    charts.appendChild(equityPanel);

    const drawdownRoot = make("div", "price-chart");
    drawdownRoot.style.height = "220px";
    const drawdownPanel = make("div", "stack");
    drawdownPanel.appendChild(make("h4", "panel-title", "Drawdown"));
    drawdownPanel.appendChild(drawdownRoot);
    charts.appendChild(drawdownPanel);
    result.append(charts);

    const equityPoints = (data.oos_equity_curve || []).map((point) => ({
      time: String(point.timestamp || "").replace(" ", "T"),
      value: Number(point.equity),
    })).filter((point) => point.time && Number.isFinite(point.value));
    chart(equityRoot, equityPoints, "#6cb2ff");
    chart(drawdownRoot, drawdownSeries(data.oos_equity_curve || []), "#ff6b6b");

    const trust = make("section", "panel");
    const trustBody = make("div", "panel-body");
    const trustHeading = make("h4", "panel-title", "Trust summary");
    trustBody.appendChild(trustHeading);
    const assessment = data.trust_assessment || {};
    const trustGrid = make("dl", "result-grid");
    const trustRows = [
      ["Parameter set trusted", String(assessment.parameter_set_trusted ?? "—")],
      ["Out-of-sample ROI", fmt(assessment.oos_roi_pct) + "%"],
      ["Walk-forward average ROI", fmt(assessment.walk_forward_avg_roi_pct) + "%"],
      ["Monte Carlo p5 ROI", assessment.monte_carlo_p5_roi_pct === null || assessment.monte_carlo_p5_roi_pct === undefined ? "—" : fmt(assessment.monte_carlo_p5_roi_pct) + "%"],
      ["Cost source", (data.simulation_assumptions || {}).cost_source || data.cost_source || "configured fallback"],
      ["Spread (bps)", fmt((data.simulation_assumptions || {}).spread_bps)],
      ["Slippage (bps)", fmt((data.simulation_assumptions || {}).slippage_bps)],
    ];
    trustRows.forEach(([term, value]) => {
      trustGrid.appendChild(make("dt", "", term));
      trustGrid.appendChild(make("dd", "", value));
    });
    trustBody.appendChild(trustGrid);
    trust.appendChild(trustBody);
    result.append(trust);

    const tradeSection = make("section", "panel");
    const tradeBody = make("div", "panel-body");
    tradeBody.appendChild(make("h4", "panel-title", "Trade list (out of sample)"));
    const trades = Array.isArray(data.oos_trades) ? data.oos_trades : [];
    if (!trades.length) {
      tradeBody.appendChild(make("p", "muted", "No completed trades in the out-of-sample window."));
    } else {
      const table = make("table", "data-table");
      const head = document.createElement("thead");
      const headRow = document.createElement("tr");
      ["Entry", "Exit", "Side", "Entry price", "Exit price", "Qty", "P&L", "Reason"].forEach((label) => {
        headRow.appendChild(make("th", "", label));
      });
      head.appendChild(headRow);
      table.appendChild(head);
      const body = document.createElement("tbody");
      trades.slice(0, 50).forEach((trade) => {
        const row = document.createElement("tr");
        [
          String(trade.entry_time || "").replace("T", " ").slice(0, 19),
          String(trade.exit_time || "").replace("T", " ").slice(0, 19),
          trade.side || "long",
          fmt(trade.entry_price),
          fmt(trade.exit_price),
          fmt(trade.quantity),
          (Number(trade.realized_pnl) >= 0 ? "+" : "") + fmt(trade.realized_pnl),
          trade.reason || "—",
        ].forEach((value) => {
          row.appendChild(make("td", "", value));
        });
        body.appendChild(row);
      });
      table.appendChild(body);
      tradeBody.appendChild(table);
      if (trades.length > 50) {
        tradeBody.appendChild(make("p", "muted", "Showing 50 of " + String(trades.length) + " trades."));
      }
    }
    tradeSection.appendChild(tradeBody);
    result.append(tradeSection);

    const disclosure = make("p", "muted");
    const splits = data.windows || data.data_splits || data.split_summary || "standalone run";
    disclosure.textContent = `Sample: ${data.candles ?? "reported in result artifact"}. Splits: ${typeof splits === "string" ? splits : "train/validation/out-of-sample."} Cost source: ${(data.simulation_assumptions || {}).cost_source || "configured fallback"}.`;
    result.append(disclosure);
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    result.textContent = "Running deterministic backtest…";
    result.classList.add("is-visible");
    result.classList.remove("is-error");
    const values = new FormData(form);
    const params = new URLSearchParams();
    const symbol = String(values.get("symbol") || "").trim();
    params.set("history_limit", String(values.get("history_limit") || 1000));
    params.set("initial_balance", String(values.get("initial_balance") || 1000));
    params.set("trade_amount", String(values.get("trade_amount") || 50));
    if (symbol) params.set("market_data_symbol", symbol);
    const fee = String(values.get("fee_rate") || "").trim();
    if (fee) params.set("fee_rate", fee);
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 22000);
    try {
      show(await window.BeaconApi.request(`/api/backtest/run?${params}`, { method: "POST", write: true, signal: controller.signal }));
    } catch (error) {
      result.classList.add("is-visible", "is-error");
      if (error?.name === "AbortError") {
        result.textContent = "Market data did not answer in time. Try again, or pick a market data provider in settings.";
        return;
      }
      if (!window.BeaconPlanError || !window.BeaconPlanError.render(result, error)) result.textContent = error.message;
    } finally {
      window.clearTimeout(timer);
    }
  });

  const presetKey = "beacon.research.presets";
  const readPresets = () => {
    try {
      const raw = window.localStorage.getItem(presetKey);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed : [];
    } catch (error) {
      return [];
    }
  };
  const writePresets = (items) => {
    try {
      window.localStorage.setItem(presetKey, JSON.stringify(items));
    } catch (error) {
      return;
    }
  };
  const presetList = document.querySelector("#preset-list");
  const presetResult = document.querySelector("#preset-result");
  const renderPresets = () => {
    if (!presetList) return;
    const items = readPresets();
    presetList.replaceChildren();
    if (!items.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "No presets saved";
      presetList.appendChild(option);
      return;
    }
    items.forEach((item, index) => {
      const option = document.createElement("option");
      option.value = String(index);
      option.textContent = item.name || "Preset " + String(index + 1);
      presetList.appendChild(option);
    });
  };
  const presetSave = document.querySelector("#preset-save");
  if (presetSave) {
    presetSave.addEventListener("click", () => {
      const name = (document.querySelector("#preset-name")?.value || "").trim();
      if (!name) {
        if (presetResult) {
          presetResult.textContent = "Enter a preset name first.";
          presetResult.classList.add("is-visible", "is-error");
        }
        return;
      }
      const values = new FormData(form);
      const item = {
        name,
        symbol: String(values.get("symbol") || "").trim(),
        history_limit: String(values.get("history_limit") || "1000"),
        initial_balance: String(values.get("initial_balance") || "1000"),
        trade_amount: String(values.get("trade_amount") || "50"),
        fee_rate: String(values.get("fee_rate") || "").trim(),
      };
      const items = readPresets();
      items.push(item);
      writePresets(items);
      renderPresets();
      if (presetResult) {
        presetResult.textContent = "Saved preset \"" + name + "\".";
        presetResult.classList.add("is-visible");
        presetResult.classList.remove("is-error");
      }
    });
  }
  const presetLoad = document.querySelector("#preset-load");
  if (presetLoad) {
    presetLoad.addEventListener("click", () => {
      const index = Number(presetList?.value);
      const items = readPresets();
      const item = items[index];
      if (!item) return;
      const symbol = document.querySelector("#backtest-symbol");
      const history = document.querySelector("#backtest-candles");
      const balance = document.querySelector("#backtest-balance");
      const amount = document.querySelector("#backtest-amount");
      const fee = document.querySelector("#backtest-fee");
      if (symbol) symbol.value = item.symbol || "";
      if (history) history.value = item.history_limit || "1000";
      if (balance) balance.value = item.initial_balance || "1000";
      if (amount) amount.value = item.trade_amount || "50";
      if (fee) fee.value = item.fee_rate || "";
      showPreview();
      if (presetResult) {
        presetResult.textContent = "Loaded preset \"" + (item.name || "") + "\".";
        presetResult.classList.add("is-visible");
        presetResult.classList.remove("is-error");
      }
    });
  }
  const presetDelete = document.querySelector("#preset-delete");
  if (presetDelete) {
    presetDelete.addEventListener("click", () => {
      const index = Number(presetList?.value);
      const items = readPresets();
      if (!Number.isFinite(index) || index < 0 || index >= items.length) return;
      const name = items[index].name;
      items.splice(index, 1);
      writePresets(items);
      renderPresets();
      if (presetResult) {
        presetResult.textContent = "Deleted preset \"" + (name || "") + "\".";
        presetResult.classList.add("is-visible");
        presetResult.classList.remove("is-error");
      }
    });
  }
  renderPresets();

  const compareButton = document.querySelector("#compare-run");
  const compareResult = document.querySelector("#compare-result");
  const renderComparison = (left, right) => {
    if (!compareResult) return;
    compareResult.replaceChildren();
    const table = document.createElement("table");
    table.className = "data-table";
    const head = document.createElement("thead");
    const headRow = document.createElement("tr");
    ["Metric", "Left #" + left.experiment_id, "Right #" + right.experiment_id].forEach((label) => {
      headRow.appendChild(make("th", "", label));
    });
    head.appendChild(headRow);
    table.appendChild(head);
    const body = document.createElement("tbody");
    const leftResult = left.result || {};
    const rightResult = right.result || {};
    const rows = [
      ["Net P&L", leftResult.net_pnl, rightResult.net_pnl],
      ["ROI %", leftResult.roi_pct, rightResult.roi_pct],
      ["Win rate %", leftResult.win_rate_pct, rightResult.win_rate_pct],
      ["Max drawdown %", leftResult.max_drawdown_pct, rightResult.max_drawdown_pct],
      ["Completed trades", leftResult.completed_trades, rightResult.completed_trades],
      ["Ending equity", leftResult.ending_equity, rightResult.ending_equity],
    ];
    rows.forEach(([label, a, b]) => {
      const row = document.createElement("tr");
      row.appendChild(make("td", "", label));
      row.appendChild(make("td", "number", fmt(a)));
      row.appendChild(make("td", "number", fmt(b)));
      body.appendChild(row);
    });
    table.appendChild(body);
    compareResult.appendChild(table);
  };
  const sweepRun = document.querySelector("#sweep-run");
  const sweepResult = document.querySelector("#sweep-result");
  if (sweepRun && sweepResult) {
    sweepRun.addEventListener("click", async () => {
      const symbol = document.querySelector("#sweep-symbol")?.value.trim() || "";
      const amounts = (document.querySelector("#sweep-amounts")?.value || "").split(",").map((v) => v.trim()).filter(Boolean);
      const fees = (document.querySelector("#sweep-fees")?.value || "").split(",").map((v) => v.trim()).filter(Boolean);
      if (!amounts.length) { sweepResult.textContent = "Enter at least one trade amount."; return; }
      const variants = amounts.map((amount, index) => ({
        label: `Amount ${amount}` + (fees[index] ? ` fee ${fees[index]}` : ""),
        trade_amount: Number(amount),
        fee_rate: fees[index] ? Number(fees[index]) : null,
      }));
      sweepRun.disabled = true;
      sweepResult.textContent = "Running sweep…";
      try {
        const answer = await window.BeaconApi.request("/api/backtest/sweep", {
          method: "POST",
          write: true,
          body: JSON.stringify({ symbol, variants }),
        });
        sweepResult.replaceChildren();
        const table = document.createElement("table");
        table.className = "data-table";
        const head = document.createElement("thead");
        const headRow = document.createElement("tr");
        ["Variant", "Net P&L", "ROI %", "Trades", "Win rate", "Drawdown"].forEach((label) => {
          const th = document.createElement("th");
          th.textContent = label;
          headRow.appendChild(th);
        });
        head.appendChild(headRow);
        table.appendChild(head);
        const body = document.createElement("tbody");
        (answer.variants || []).forEach((row) => {
          const tr = document.createElement("tr");
          [row.label, row.error || fmt(row.net_pnl), row.error || fmt(row.roi_pct), row.error || row.completed_trades, row.error || fmt(row.win_rate_pct), row.error || fmt(row.max_drawdown_pct)].forEach((value) => {
            const td = document.createElement("td");
            td.textContent = String(value ?? "—");
            tr.appendChild(td);
          });
          body.appendChild(tr);
        });
        table.appendChild(body);
        sweepResult.appendChild(table);
      } catch (error) {
        sweepResult.textContent = error.message || "Could not run the sweep.";
      } finally {
        sweepRun.disabled = false;
      }
    });
  }

  if (compareButton) {
    compareButton.addEventListener("click", async () => {
      const leftId = document.querySelector("#compare-left")?.value;
      const rightId = document.querySelector("#compare-right")?.value;
      if (!leftId || !rightId) return;
      compareButton.disabled = true;
      try {
        const [left, right] = await Promise.all([
          window.BeaconApi.request("/api/research/experiments/" + encodeURIComponent(leftId)),
          window.BeaconApi.request("/api/research/experiments/" + encodeURIComponent(rightId)),
        ]);
        renderComparison(left, right);
      } catch (error) {
        if (compareResult) compareResult.textContent = error.message || "Could not compare experiments.";
      } finally {
        compareButton.disabled = false;
      }
    });
  }
})();
