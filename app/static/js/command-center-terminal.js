/* Command Center terminal shell: dock tabs.
   The watchlist is filled by the shared workspace.js script on Command Center,
   Market Intelligence and Signal Dashboard. */
(() => {
  "use strict";

  const wireDock = () => {
    const dock = document.querySelector("[data-dock]");
    if (!dock) return;
    const tabs = [...dock.querySelectorAll("[data-dock-tab]")];
    const panels = [...dock.querySelectorAll("[data-dock-panel]")];
    const select = (name) => {
      tabs.forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.dockTab === name)));
      panels.forEach((panel) => { panel.hidden = panel.dataset.dockPanel !== name; });
    };
    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => select(tab.dataset.dockTab));
      tab.addEventListener("keydown", (event) => {
        let next = null;
        if (event.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
        else if (event.key === "ArrowLeft") next = tabs[(index - 1 + tabs.length) % tabs.length];
        else if (event.key === "Home") next = tabs[0];
        else if (event.key === "End") next = tabs[tabs.length - 1];
        if (!next) return;
        event.preventDefault();
        select(next.dataset.dockTab);
        next.focus();
      });
    });
    if (tabs.length) select(tabs[0].dataset.dockTab);
  };

  const start = () => {
    wireDock();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
