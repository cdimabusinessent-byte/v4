(() => {
  "use strict";
  const input = document.getElementById("stress-move");
  const symbolInput = document.getElementById("stress-symbol");
  const output = document.getElementById("stress-result");
  const rows = document.getElementById("stress-rows");
  if (!input || !output || !rows) return;
  let timer = null;
  let requestId = 0;

  const renderRows = (items) => {
    rows.replaceChildren();
    const table = rows.closest(".table-shell");
    if (table) table.hidden = items.length === 0;
    items.forEach((item) => {
      const tr = document.createElement("tr");
      [item.symbol, Number(item.gross_notional).toFixed(2), Number(item.signed_notional).toFixed(2), Number(item.estimated_impact).toFixed(2)].forEach((value, index) => {
        const cell = document.createElement(index === 0 ? "th" : "td");
        if (index > 0) cell.className = "number";
        cell.textContent = String(value);
        tr.appendChild(cell);
      });
      rows.appendChild(tr);
    });
  };

  const update = async () => {
    const current = ++requestId;
    const params = new URLSearchParams();
    params.set("move_pct", String(input.value || 0));
    if (symbolInput && symbolInput.value) params.set("symbol", symbolInput.value);
    try {
      const response = await fetch("/api/risk/stress-test?" + params.toString(), {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error("stress request failed");
      const data = await response.json();
      if (current !== requestId) return;
      output.textContent = data.message || "No stress result.";
      renderRows(Array.isArray(data.items) ? data.items : []);
    } catch (error) {
      if (current !== requestId) return;
      output.textContent = "Could not compute the stress result.";
    }
  };

  const schedule = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(update, 150);
  };
  input.addEventListener("input", schedule);
  symbolInput?.addEventListener("change", schedule);
})();
