(() => {
  // Label every cell from its header so phones can stack rows as cards.
  function labelCells(table) {
    const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
    if (!heads.length) return;
    table.querySelectorAll("tbody tr").forEach((row) => {
      [...row.children].forEach((cell, index) => {
        if (cell.tagName !== "TD" || cell.hasAttribute("colspan") || !heads[index]) return;
        cell.dataset.label = heads[index];
      });
    });
    // Stack even an empty table so the header row does not overflow on a phone.
    table.dataset.stacked = "true";
  }
  // The filter input keeps the text the operator typed; only the rows change.
  function applyFilter(input) {
    const table = document.querySelector(input.dataset.tableFilter);
    if (!table) return;
    const query = input.value.trim().toLowerCase();
    table.querySelectorAll("tbody tr").forEach((row) => { row.hidden = Boolean(query) && !row.textContent.toLowerCase().includes(query); });
  }
  function refresh() {
    document.querySelectorAll("table.data-table").forEach(labelCells);
    document.querySelectorAll("[data-table-filter]").forEach(applyFilter);
  }
  document.querySelectorAll("table.data-table").forEach(labelCells);
  document.querySelectorAll("[data-table-filter]").forEach((input) => {
    if (document.querySelector(input.dataset.tableFilter)) input.addEventListener("input", () => applyFilter(input));
  });
  document.querySelectorAll("[data-tabs]").forEach((tabs) => {
    const buttons = tabs.querySelectorAll("[role=tab]");
    buttons.forEach((button) => button.addEventListener("click", () => {
      buttons.forEach((item) => item.setAttribute("aria-selected", String(item === button)));
      document.querySelectorAll(`[data-tab-group="${tabs.dataset.tabs}"]`).forEach((panel) => { panel.hidden = panel.id !== button.getAttribute("aria-controls"); });
    }));
  });
  // Fresh rows after a reconnect re-check need their card labels and filter again.
  window.BeaconTables = { refresh };
})();
