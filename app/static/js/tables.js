(() => {
  // Label every cell from its header so phones can stack rows as cards.
  document.querySelectorAll("table.data-table").forEach((table) => {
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
  });
  document.querySelectorAll("[data-table-filter]").forEach((input) => {
    const table = document.querySelector(input.dataset.tableFilter);
    if (!table) return;
    input.addEventListener("input", () => {
      const query = input.value.trim().toLowerCase();
      table.querySelectorAll("tbody tr").forEach((row) => { row.hidden = query && !row.textContent.toLowerCase().includes(query); });
    });
  });
  document.querySelectorAll("[data-tabs]").forEach((tabs) => {
    const buttons = tabs.querySelectorAll("[role=tab]");
    buttons.forEach((button) => button.addEventListener("click", () => {
      buttons.forEach((item) => item.setAttribute("aria-selected", String(item === button)));
      document.querySelectorAll(`[data-tab-group="${tabs.dataset.tabs}"]`).forEach((panel) => { panel.hidden = panel.id !== button.getAttribute("aria-controls"); });
    }));
  });
})();
