(() => {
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
