(function () {
  "use strict";

  function initAutoTradeToggles() {
    const root = document.querySelector("#auto-trade-toggles");
    if (!root) return;
    const render = (items) => {
      if (!items || !items.length) {
        root.innerHTML = "<p class=\"muted\">No execution pairs configured.</p>";
        return;
      }
      root.innerHTML = items
        .map(
          (item) =>
            `<label class="screen-row"><input type="checkbox" data-auto-trade-symbol="${item.symbol}" ${item.enabled ? "checked" : ""}> <span><strong>${item.symbol}</strong> ${item.enabled ? "auto trading on" : "auto trading off (manual)"}</span></label>`
        )
        .join("");
      root.querySelectorAll("input[data-auto-trade-symbol]").forEach((box) => {
        box.addEventListener("change", async () => {
          const symbol = box.getAttribute("data-auto-trade-symbol");
          try {
            const res = await fetch("/api/settings/auto-trade-symbol", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ symbol, enabled: box.checked }),
            });
            if (!res.ok) throw new Error("Save failed");
            const data = await res.json();
            render(data.items || []);
          } catch (e) {
            box.checked = !box.checked;
            alert(e.message);
          }
        });
      });
    };
    fetch("/api/settings/auto-trade-symbols")
      .then((r) => r.json())
      .then((d) => render(d.items || []))
      .catch(() => {
        root.innerHTML = "<p class=\"muted\">Could not load pairs.</p>";
      });
  }

  function initBlotterTabs() {
    const tabs = document.querySelectorAll("[data-blotter-tab]");
    const panels = document.querySelectorAll("[data-tab-panel]");
    const show = (name) => {
      panels.forEach((p) => {
        p.hidden = p.getAttribute("data-tab-panel") !== name;
      });
      tabs.forEach((t) => {
        const active = t.getAttribute("data-blotter-tab") === name;
        t.classList.toggle("is-active", active);
        t.setAttribute("aria-selected", active ? "true" : "false");
      });
    };
    tabs.forEach((t) =>
      t.addEventListener("click", () => show(t.getAttribute("data-blotter-tab")))
    );
  }

  function labelTablesForMobile() {
    document.querySelectorAll(".data-table").forEach((table) => {
      table.setAttribute("data-stacked", "");
      const headers = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
      table.querySelectorAll("tbody tr").forEach((row) => {
        [...row.querySelectorAll("td")].forEach((cell, index) => {
          if (headers[index] && !cell.hasAttribute("data-label")) {
            cell.setAttribute("data-label", headers[index]);
          }
        });
      });
    });
  }

  function init() {
    initAutoTradeToggles();
    initBlotterTabs();
    labelTablesForMobile();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
