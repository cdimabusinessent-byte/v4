(function () {
  "use strict";

  let cachedCommands = null;
  function buildCommands() {
    if (cachedCommands) return cachedCommands;
    const cmds = [];
    let nav = (window.BEACON_NAV && Array.isArray(window.BEACON_NAV)) ? window.BEACON_NAV : [];
    if (!nav.length) {
      try {
        const el = document.getElementById("beacon-nav-data");
        if (el && el.textContent) nav = JSON.parse(el.textContent);
        if (!Array.isArray(nav)) nav = [];
      } catch (e) { nav = []; }
    }
    nav.forEach(function (item) {
      cmds.push({ label: item.label, hint: item.href, href: item.href, id: item.id });
    });
    // Symbol quick actions from the current symbol list.
    try {
      const symEl = document.getElementById("beacon-symbol-data");
      const symbols = symEl && symEl.textContent ? JSON.parse(symEl.textContent) : [];
      if (Array.isArray(symbols)) {
        symbols.forEach(function (sym) {
          cmds.push({ label: "Chart: " + sym, hint: "Open on Market Intelligence", href: "/ui/market-intelligence?symbol=" + encodeURIComponent(sym), id: "symbol-chart" });
          cmds.push({ label: "Signal: " + sym, hint: "Open on Signal Dashboard", href: "/ui/signal-dashboard?symbol=" + encodeURIComponent(sym), id: "symbol-signal" });
        });
      }
    } catch (e) { /* ignore malformed symbol data */ }
    cmds.push({ label: "Toggle theme", hint: "Light / dark", action: "toggle-theme" });
    cmds.push({ label: "Keyboard shortcuts", hint: "?", action: "open-shortcuts" });
    cmds.push({ label: "Focus symbol search", hint: "/", action: "focus-search" });
    cmds.push({ label: "Sign out", hint: "End session", action: "sign-out" });
    cachedCommands = cmds;
    return cmds;
  }

  let overlay = null;
  let input = null;
  let list = null;
  let activeIndex = 0;
  let filtered = [];
  let lastFocus = null;

  function ensureDom() {
    if (overlay) return;
    overlay = document.createElement("div");
    overlay.className = "command-palette";
    overlay.hidden = true;
    overlay.innerHTML =
      '<div class="command-palette__dialog" role="dialog" aria-modal="true" aria-label="Command palette">' +
      '<input class="command-palette__input" type="text" role="combobox" aria-expanded="true" aria-controls="command-palette-list" aria-autocomplete="list" aria-label="Type a command or page" placeholder="Type a command or page…" autocomplete="off" />' +
      '<ul class="command-palette__list" id="command-palette-list" role="listbox"></ul>' +
      '</div>';
    document.body.appendChild(overlay);
    input = overlay.querySelector(".command-palette__input");
    list = overlay.querySelector(".command-palette__list");

    overlay.addEventListener("click", function (e) {
      if (e.target === overlay) close();
    });
    input.addEventListener("input", function () { render(input.value); });
    input.addEventListener("keydown", function (e) {
      if (e.key === "Escape") { e.preventDefault(); close(); return; }
      if (e.key === "ArrowDown") { e.preventDefault(); activeIndex = Math.min(activeIndex + 1, filtered.length - 1); paint(); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); activeIndex = Math.max(activeIndex - 1, 0); paint(); return; }
      if (e.key === "Enter") { e.preventDefault(); runActive(); return; }
    });
  }

  function open() {
    ensureDom();
    lastFocus = document.activeElement;
    overlay.hidden = false;
    input.value = "";
    activeIndex = 0;
    render("");
    setTimeout(function () { input.focus(); }, 0);
  }

  function close() {
    if (!overlay || overlay.hidden) return;
    overlay.hidden = true;
    if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
    lastFocus = null;
  }

  function runActive() {
    const cmd = filtered[activeIndex];
    if (!cmd) return;
    close();
    if (cmd.href) { window.location.href = cmd.href; return; }
    if (cmd.action === "toggle-theme") {
      const btn = document.getElementById("theme-toggle");
      if (btn) btn.click();
      return;
    }
    if (cmd.action === "open-shortcuts") {
      if (window.BeaconShortcuts) window.BeaconShortcuts.open();
      return;
    }
    if (cmd.action === "focus-search") {
      if (window.BeaconShortcuts && window.BeaconShortcuts.focusSearch) window.BeaconShortcuts.focusSearch();
      return;
    }
    if (cmd.action === "sign-out") {
      fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" })
        .finally(function () { window.location.href = "/"; });
      return;
    }
  }

  function render(q) {
    const all = buildCommands();
    const needle = (q || "").trim().toLowerCase();
    filtered = needle
      ? all.filter(function (c) {
          return (c.label + " " + (c.hint || "") + " " + (c.id || "")).toLowerCase().indexOf(needle) !== -1;
        })
      : all;
    if (activeIndex >= filtered.length) activeIndex = 0;
    paint();
  }

  function paint() {
    if (!list) return;
    list.innerHTML = "";
    if (!filtered.length) {
      const empty = document.createElement("li");
      empty.className = "command-palette__empty";
      empty.textContent = "No matches.";
      list.appendChild(empty);
      return;
    }
    filtered.forEach(function (cmd, i) {
      const li = document.createElement("li");
      const active = i === activeIndex;
      li.className = "command-palette__item" + (active ? " is-active" : "");
      li.id = "command-palette-item-" + i;
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", active ? "true" : "false");
      li.innerHTML =
        '<span class="command-palette__item-label"></span>' +
        '<span class="command-palette__item-hint"></span>';
      li.querySelector(".command-palette__item-label").textContent = cmd.label;
      li.querySelector(".command-palette__item-hint").textContent = cmd.hint || "";
      li.addEventListener("click", function () { activeIndex = i; runActive(); });
      li.addEventListener("mouseenter", function () { activeIndex = i; paint(); });
      list.appendChild(li);
    });
    if (input && filtered.length) input.setAttribute("aria-activedescendant", "command-palette-item-" + activeIndex);
    else if (input) input.removeAttribute("aria-activedescendant");
  }

  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && (e.key === "k" || e.key === "K")) {
      e.preventDefault();
      if (overlay && !overlay.hidden) close(); else open();
    }
  });

  // Optional trigger button (if present).
  document.addEventListener("DOMContentLoaded", function () {
    const trigger = document.getElementById("command-palette-trigger");
    if (trigger) trigger.addEventListener("click", open);
  });
})();