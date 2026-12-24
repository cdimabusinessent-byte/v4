/* Phase 4 keyboard shortcuts and the shortcut help dialog.
   Presentation only: it moves to existing pages and focuses fields. */
(() => {
  "use strict";

  const NAV_KEYS = {
    c: "/ui/command-center",
    m: "/ui/market-intelligence",
    t: "/ui/signal-dashboard",
    s: "/ui/strategies",
    l: "/ui/paper-ledger",
    r: "/ui/portfolio-risk",
    p: "/ui/positions-execution",
    o: "/ui/operations",
    a: "/ui/administration",
    b: "/ui/billing",
  };

  const dialog = () => document.getElementById("shortcuts-dialog");

  const openShortcuts = () => {
    const node = dialog();
    if (!node) return;
    if (typeof node.showModal === "function") {
      if (!node.open) node.showModal();
    } else {
      node.setAttribute("open", "");
    }
  };

  const focusSearch = () => {
    const candidates = [document.getElementById("symbol-search"), ...document.querySelectorAll("[data-watchlist-filter]")];
    const target = candidates.find((node) => node && node.offsetParent !== null && !node.disabled);
    if (!target) return false;
    target.focus();
    if (typeof target.select === "function" && target.tagName === "INPUT") target.select();
    return true;
  };

  window.BeaconShortcuts = { open: openShortcuts, focusSearch };

  document.querySelectorAll("[data-shortcuts-open]").forEach((button) => {
    button.addEventListener("click", openShortcuts);
  });

  const isTyping = (target) => {
    if (!(target instanceof Element)) return false;
    if (target.isContentEditable) return true;
    return Boolean(target.closest("input, textarea, select, [contenteditable='true']"));
  };

  const overlayOpen = () => {
    if (document.body.classList.contains("sheet-open")) return true;
    return Boolean(
      document.querySelector("dialog[open], .side-drawer:not([hidden]), .more-sheet:not([hidden]), .command-palette:not([hidden])")
    );
  };

  let waitingForG = false;
  let gTimer = 0;
  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.isComposing) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (isTyping(event.target) || overlayOpen()) return;

    if (event.key === "?") {
      event.preventDefault();
      openShortcuts();
      return;
    }
    if (event.key === "/") {
      if (focusSearch()) event.preventDefault();
      return;
    }
    const key = event.key.toLowerCase();
    if (waitingForG) {
      waitingForG = false;
      window.clearTimeout(gTimer);
      if (NAV_KEYS[key]) {
        event.preventDefault();
        window.location.href = NAV_KEYS[key];
      }
      return;
    }
    if (key === "g") {
      waitingForG = true;
      gTimer = window.setTimeout(() => { waitingForG = false; }, 1500);
    }
  });
})();
