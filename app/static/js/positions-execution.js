(function () {
  "use strict";

  function initAutoTradeToggles() {
    const root = document.querySelector("#auto-trade-toggles");
    if (!root) return;
    const status = document.querySelector("#auto-trade-status");
    const say = (text, isError) => {
      if (!status) return;
      status.textContent = text;
      status.classList.add("is-visible");
      status.classList.toggle("is-error", Boolean(isError));
    };
    const render = (items) => {
      root.replaceChildren();
      if (!items || !items.length) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "No execution pairs configured.";
        root.appendChild(empty);
        return;
      }
      items.forEach((item) => {
        const label = document.createElement("label");
        label.className = "screen-row";
        const box = document.createElement("input");
        box.type = "checkbox";
        box.dataset.autoTradeSymbol = String(item.symbol || "");
        box.checked = Boolean(item.enabled);
        const text = document.createElement("span");
        const name = document.createElement("strong");
        name.textContent = String(item.symbol || "");
        text.appendChild(name);
        text.appendChild(
          document.createTextNode(item.enabled ? " auto trading on" : " auto trading off (manual)")
        );
        label.appendChild(box);
        label.appendChild(document.createTextNode(" "));
        label.appendChild(text);
        root.appendChild(label);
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
            say("Saved auto trading for " + symbol + ".");
            render(data.items || []);
          } catch (e) {
            box.checked = !box.checked;
            say(e.message || "Save failed", true);
          }
        });
      });
    };
    fetch("/api/settings/auto-trade-symbols")
      .then((r) => r.json())
      .then((d) => render(d.items || []))
      .catch(() => {
        root.replaceChildren();
        const failed = document.createElement("p");
        failed.className = "muted";
        failed.textContent = "Could not load pairs.";
        root.appendChild(failed);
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
