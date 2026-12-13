(() => {
  "use strict";

  const form = document.querySelector("#backtest-form");
  const result = document.querySelector("#backtest-result");
  if (!form || !result) return;

  const show = (data) => {
    result.replaceChildren();
    const heading = document.createElement("h3");
    heading.textContent = "Backtest result";
    result.append(heading);
    const metrics = data.metrics || data.summary || data;
    const keys = ["net_profit", "total_return", "sharpe_ratio", "sortino_ratio", "max_drawdown", "profit_factor", "trade_count", "transaction_costs"];
    const grid = document.createElement("dl");
    grid.className = "result-grid";
    let rendered = 0;
    keys.forEach((key) => {
      if (metrics[key] === undefined || metrics[key] === null) return;
      const term = document.createElement("dt");
      term.textContent = key.replaceAll("_", " ");
      const value = document.createElement("dd");
      value.textContent = String(metrics[key]);
      grid.append(term, value);
      rendered += 1;
    });
    if (rendered) result.append(grid);
    const disclosure = document.createElement("p");
    const sample = data.sample_size ?? data.total_bars ?? data.history_limit ?? "reported in result artifact";
    const splits = data.data_splits || data.split_summary || "standalone run; ingest into immutable experiment for train/validation/OOS evidence";
    const artifact = data.artifact_hash || data.dataset_fingerprint || "not ingested—no immutable hash assigned";
    disclosure.textContent = `Sample: ${sample}. Splits: ${typeof splits === "string" ? splits : JSON.stringify(splits)}. Cost source: ${data.cost_source || data.transaction_cost_source || "configured fallback/response disclosure"}. Artifact: ${artifact}.`;
    result.append(disclosure);
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    result.textContent = "Running deterministic backtest…";
    const values = new FormData(form);
    const params = new URLSearchParams();
    const symbol = String(values.get("symbol") || "").trim();
    params.set("history_limit", String(values.get("history_limit") || 1000));
    params.set("initial_balance", String(values.get("initial_balance") || 1000));
    params.set("trade_amount", String(values.get("trade_amount") || 50));
    if (symbol) params.set("market_data_symbol", symbol);
    const fee = String(values.get("fee_rate") || "").trim();
    if (fee) params.set("fee_rate", fee);
    try {
      show(await window.BeaconApi.request(`/api/backtest/run?${params}`, { method: "POST", write: true }));
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return;
      result.classList.remove("is-plan-error");
      result.textContent = error.message;
    }
  });
})();
