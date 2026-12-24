/* Desktop terminal shell: rail toggle, symbol search and activity dock.
   Presentation only. It reads the symbol list the page already renders and
   never sends a write. */
(() => {
  "use strict";

  const wireRail = () => {
    const rail = document.querySelector("#nav-rail");
    const toggle = document.querySelector("#rail-toggle");
    if (!rail || !toggle) return;
    const setOpen = (open) => {
      rail.classList.toggle("nav-rail--pinned", open);
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute("aria-label", open ? "Collapse menu" : "Expand menu");
      const text = toggle.querySelector(".nav-text");
      if (text) text.textContent = open ? "Close" : "Menu";
    };
    toggle.addEventListener("click", () => setOpen(!rail.classList.contains("nav-rail--pinned")));
  };

  const wireSymbolSearch = () => {
    const form = document.querySelector("#symbol-search-form");
    const input = document.querySelector("#symbol-search");
    const data = document.querySelector("#beacon-symbol-data");
    const list = document.querySelector("#symbol-search-options");
    if (!form || !input) return;
    if (data && list) {
      try {
        const symbols = JSON.parse(data.textContent || "[]");
        if (Array.isArray(symbols)) {
          for (const symbol of symbols) {
            if (!symbol) continue;
            const option = document.createElement("option");
            option.value = String(symbol);
            list.append(option);
          }
        }
      } catch {
        // A bad payload leaves the field usable as a plain text search.
      }
    }
    form.addEventListener("submit", (event) => {
      const value = input.value.trim();
      if (!value) {
        event.preventDefault();
        input.focus();
        return;
      }
      input.value = value;
    });
  };

  const wireDock = () => {
    const dock = document.querySelector("[data-shell-dock]");
    if (!dock) return;
    const tabs = [...dock.querySelectorAll("[data-shell-dock-tab]")];
    const panels = [...dock.querySelectorAll("[data-shell-dock-panel]")];
    const closeAll = () => {
      dock.dataset.open = "false";
      tabs.forEach((tab) => tab.setAttribute("aria-selected", "false"));
      panels.forEach((panel) => { panel.hidden = true; });
    };
    const open = (name) => {
      dock.dataset.open = "true";
      tabs.forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.shellDockTab === name)));
      panels.forEach((panel) => { panel.hidden = panel.dataset.shellDockPanel !== name; });
    };
    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => {
        const name = tab.dataset.shellDockTab;
        if (dock.dataset.open === "true" && tab.getAttribute("aria-selected") === "true") {
          closeAll();
        } else {
          open(name);
        }
      });
      tab.addEventListener("keydown", (event) => {
        let next = null;
        if (event.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
        else if (event.key === "ArrowLeft") next = tabs[(index - 1 + tabs.length) % tabs.length];
        else if (event.key === "Home") next = tabs[0];
        else if (event.key === "End") next = tabs[tabs.length - 1];
        if (!next) return;
        event.preventDefault();
        open(next.dataset.shellDockTab);
        next.focus();
      });
    });
    const close = dock.querySelector("[data-shell-dock-close]");
    if (close) close.addEventListener("click", closeAll);
    closeAll();
  };

  const start = () => {
    wireRail();
    wireSymbolSearch();
    wireDock();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
