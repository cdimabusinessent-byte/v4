(() => {
  "use strict";

  // Phone-only interactions:
  // 1. Table rows (and watchlist cards) open their labelled values in a
  //    bottom sheet instead of forcing sideways scrolling.
  // 2. A watchlist table becomes a swipeable card carousel.
  // 3. Any element marked data-sticky-actions stays within thumb reach.
  const phone = window.matchMedia("(max-width: 767px)");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const scrollBehavior = () => (reduceMotion.matches ? "auto" : "smooth");

  // Keep Tab focus inside an open sheet or drawer.
  const trapTab = (container, event) => {
    if (event.key !== "Tab") return;
    const focusable = [...container.querySelectorAll("a, button, [tabindex]:not([tabindex='-1'])")]
      .filter((node) => node.offsetParent !== null);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  // --- Desktop-only controls -----------------------------------------------
  // Phones show the control with its reason. The control stays disabled and
  // inert so a risky action cannot run from a small screen.
  const desktopRestricted = [...document.querySelectorAll(".desktop-restricted")];
  const desktopControlSelector = "button, input, select, textarea, a[href]";
  desktopRestricted.forEach((node) => {
    if (node.matches(desktopControlSelector)) {
      node.dataset.desktopWasDisabled = node.disabled ? "true" : "false";
    }
  });
  const syncDesktopRestricted = () => {
    const restricted = phone.matches;
    desktopRestricted.forEach((node) => {
      if (node.matches(desktopControlSelector)) {
        node.disabled = restricted ? true : node.dataset.desktopWasDisabled === "true";
      }
      node.toggleAttribute("inert", restricted);
      if (restricted) node.setAttribute("aria-disabled", "true");
      else node.removeAttribute("aria-disabled");
    });
  };
  if (phone.addEventListener) phone.addEventListener("change", syncDesktopRestricted);
  else if (phone.addListener) phone.addListener(syncDesktopRestricted);
  window.addEventListener("resize", syncDesktopRestricted);
  syncDesktopRestricted();

  // --- Bottom-sheet details ------------------------------------------------
  const sheet = document.getElementById("detail-sheet");
  const sheetBody = document.getElementById("detail-sheet-body");
  const sheetTitle = document.getElementById("detail-sheet-title");
  const sheetPanel = sheet ? sheet.querySelector("[data-detail-panel]") : null;
  const sheetClose = sheet ? sheet.querySelector("[data-detail-close]") : null;
  let returnFocusTo = null;

  function closeDetails() {
    if (!sheet || sheet.hidden) return;
    sheet.hidden = true;
    document.body.classList.remove("sheet-open");
    document.removeEventListener("keydown", onSheetKeydown);
    if (returnFocusTo && typeof returnFocusTo.focus === "function") returnFocusTo.focus();
    returnFocusTo = null;
  }

  function onSheetKeydown(event) {
    if (event.key === "Escape") {
      event.preventDefault();
      closeDetails();
      return;
    }
    if (event.key !== "Tab") return;
    const focusable = [...sheet.querySelectorAll("a, button, [tabindex]:not([tabindex='-1'])")]
      .filter((node) => node.offsetParent !== null);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function openDetails(title, rows) {
    if (!sheet || !sheetBody) return;
    returnFocusTo = document.activeElement;
    if (sheetTitle) sheetTitle.textContent = title || "Details";
    sheetBody.replaceChildren();
    if (!rows.length) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "No details to show.";
      sheetBody.append(empty);
    } else {
      const list = document.createElement("dl");
      list.className = "detail-list";
      rows.forEach(([label, value]) => {
        const term = document.createElement("dt");
        term.textContent = label;
        const detail = document.createElement("dd");
        detail.textContent = value;
        list.append(term, detail);
      });
      sheetBody.append(list);
    }
    sheet.hidden = false;
    document.body.classList.add("sheet-open");
    document.addEventListener("keydown", onSheetKeydown);
    if (sheetClose) sheetClose.focus();
  }

  if (sheet) {
    sheetClose?.addEventListener("click", () => closeDetails());
    sheet.addEventListener("click", (event) => {
      if (sheetPanel && sheetPanel.contains(event.target)) return;
      closeDetails();
    });
  }

  function rowDetails(row) {
    return [...row.querySelectorAll("td[data-label]")]
      .filter((cell) => !cell.classList.contains("empty-state"))
      .map((cell) => [cell.getAttribute("data-label"), cell.textContent.replace(/\s+/g, " ").trim() || "—"])
      .filter(([label]) => Boolean(label));
  }

  function rowTitle(row, rows) {
    const first = row.querySelector("td");
    const strong = first ? first.querySelector("strong") : null;
    const firstText = (strong ? strong.textContent : first ? first.textContent : "").replace(/\s+/g, " ").trim();
    if (firstText && firstText.length <= 60) return firstText;
    return rows.length ? rows[0][0] + " details" : "Details";
  }

  // Tapping a labelled table row on a phone opens the details sheet. Links,
  // buttons and form fields inside a row keep their own behaviour.
  document.addEventListener("click", (event) => {
    if (!phone.matches || !sheet) return;
    const target = event.target;
    if (!(target instanceof Element)) return;
    if (target.closest("a, button, input, select, textarea, label, [data-detail-card]")) return;
    const row = target.closest("table.data-table tbody tr");
    if (!row || row.hidden) return;
    const rows = rowDetails(row);
    if (!rows.length) return;
    openDetails(rowTitle(row, rows), rows);
  });

  // --- Swipeable watchlist ------------------------------------------------
  function makeButton(className, text, label) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = className;
    if (text) button.textContent = text;
    if (label) button.setAttribute("aria-label", label);
    return button;
  }

  function buildWatchCard(row) {
    const cells = [...row.querySelectorAll("td")];
    const symbolCell = cells[0];
    const symbol = symbolCell ? symbolCell.textContent.replace(/\s+/g, " ").trim() : "";
    if (!symbol) return null;
    const card = document.createElement("article");
    card.className = "watch-card";
    card.setAttribute("aria-label", symbol);

    const head = document.createElement("header");
    head.className = "watch-card__head";
    const name = document.createElement("strong");
    name.textContent = symbol;
    head.append(name);
    const badge = cells[1] ? cells[1].querySelector(".badge") : null;
    if (badge) head.append(badge.cloneNode(true));
    card.append(head);

    const labelled = cells
      .filter((cell) => cell !== symbolCell && cell.getAttribute("data-label"))
      .map((cell) => ({ label: cell.getAttribute("data-label"), value: cell.textContent.replace(/\s+/g, " ").trim() || "—" }));
    const preferred = labelled.filter((item) => /price|regime|confidence/i.test(item.label));
    const facts = preferred.length ? preferred : labelled.slice(0, 3);
    if (facts.length) {
      const list = document.createElement("dl");
      list.className = "watch-card__facts";
      facts.forEach((item) => {
        const term = document.createElement("dt");
        term.textContent = item.label;
        const value = document.createElement("dd");
        value.textContent = item.value;
        list.append(term, value);
      });
      card.append(list);
    }

    const actions = document.createElement("div");
    actions.className = "watch-card__actions";
    const details = makeButton("btn btn--sm", "Details", "Show details for " + symbol);
    details.setAttribute("data-detail-card", symbol);
    details.addEventListener("click", () => {
      const rows = rowDetails(row);
      if (rows.length) openDetails(symbol, rows);
    });
    actions.append(details);
    card.append(actions);
    return card;
  }

  function initWatchlist(table) {
    if (table.dataset.watchlistReady) return;
    const shell = table.closest(".table-shell");
    const section = table.closest("section, article");
    if (!shell || !section) return;
    const rows = [...table.querySelectorAll("tbody tr")].filter((row) => !row.querySelector("td.empty-state"));
    const cards = rows.map(buildWatchCard).filter(Boolean);
    if (!cards.length) return;
    table.dataset.watchlistReady = "true";
    shell.classList.add("watchlist-source-hidden");

    const wrap = document.createElement("div");
    wrap.className = "watchlist-swipe";

    const track = document.createElement("div");
    track.className = "watchlist-track";
    track.tabIndex = 0;
    track.setAttribute("role", "group");
    track.setAttribute("aria-roledescription", "carousel");
    track.setAttribute("aria-label", "Watchlist. Swipe or use the arrow keys to move between pairs.");
    cards.forEach((card) => track.append(card));

    const controls = document.createElement("div");
    controls.className = "watchlist-controls";
    const dots = document.createElement("div");
    dots.className = "watchlist-dots";
    const prev = makeButton("btn btn--sm watchlist-arrow", "Previous", "Previous pair");
    prev.textContent = "‹";
    const next = makeButton("btn btn--sm watchlist-arrow", "Next", "Next pair");
    next.textContent = "›";
    const nav = document.createElement("div");
    nav.className = "watchlist-nav";
    nav.append(prev, next);

    const dotButtons = cards.map((card, index) => {
      const dot = document.createElement("button");
      dot.type = "button";
      dot.className = "watchlist-dot";
      dot.setAttribute("aria-label", "Show " + card.getAttribute("aria-label"));
      dot.setAttribute("aria-current", index === 0 ? "true" : "false");
      dot.addEventListener("click", () => scrollToCard(index));
      dots.append(dot);
      return dot;
    });

    controls.append(dots, nav);
    wrap.append(track, controls);
    shell.parentNode.insertBefore(wrap, shell);

    const step = () => {
      const first = cards[0];
      const gap = parseFloat(getComputedStyle(track).columnGap || "0") || 0;
      return first.getBoundingClientRect().width + gap;
    };

    function scrollToCard(index) {
      const card = cards[index];
      if (!card) return;
      const left = card.getBoundingClientRect().left - track.getBoundingClientRect().left + track.scrollLeft;
      track.scrollTo({ left, behavior: scrollBehavior() });
    }

    function updateControls() {
      // Hidden screens measure as zero. Wait until the carousel is visible.
      if (track.clientWidth === 0) return;
      const max = track.scrollWidth - track.clientWidth;
      prev.disabled = track.scrollLeft <= 2;
      next.disabled = track.scrollLeft >= max - 2;
      const current = Math.max(0, Math.min(cards.length - 1, Math.round(track.scrollLeft / Math.max(1, step()))));
      dotButtons.forEach((dot, index) => dot.setAttribute("aria-current", index === current ? "true" : "false"));
    }

    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => updateControls()).observe(track);
    }
    prev.addEventListener("click", () => track.scrollBy({ left: -step(), behavior: scrollBehavior() }));
    next.addEventListener("click", () => track.scrollBy({ left: step(), behavior: scrollBehavior() }));
    track.addEventListener("scroll", () => window.requestAnimationFrame(updateControls), { passive: true });
    track.addEventListener("keydown", (event) => {
      if (event.target !== track) return;
      if (event.key === "ArrowRight") {
        event.preventDefault();
        next.click();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        prev.click();
      }
    });

    const filterInput = [...section.querySelectorAll("[data-table-filter]")]
      .find((input) => input.dataset.tableFilter === "#" + table.id);
    if (filterInput) {
      filterInput.addEventListener("input", () => {
        const query = filterInput.value.trim().toLowerCase();
        cards.forEach((card) => {
          card.hidden = Boolean(query) && !card.textContent.toLowerCase().includes(query);
        });
        updateControls();
      });
    }

    updateControls();
  }

  function initWatchlists() {
    document.querySelectorAll("table[data-watchlist-swipe]").forEach(initWatchlist);
  }
  initWatchlists();
  window.BeaconMobileUx = { refresh: initWatchlists };

  // --- Sticky action bar ---------------------------------------------------
  // CSS pins these bars above the tab bar on phones. The body class adds room
  // at the end of the page so the bar never covers the last control.
  if (document.querySelector("[data-sticky-actions]")) {
    document.body.classList.add("has-sticky-actions");
  }
  const syncTabbarHeight = () => {
    const tabbar = document.querySelector(".tabbar");
    if (tabbar) {
      document.documentElement.style.setProperty("--tabbar-height", tabbar.offsetHeight + "px");
    }
  };
  syncTabbarHeight();
  window.addEventListener("resize", syncTabbarHeight);

  // --- Mobile status sheet ------------------------------------------------
  // Phase 3: the compact phone header opens mode and account details in a
  // bottom sheet instead of stacking status chips in the top bar.
  const statusButton = document.getElementById("mobile-status-button");
  const statusSheet = document.getElementById("status-sheet");
  if (statusButton && statusSheet) {
    const panel = statusSheet.querySelector("[data-status-panel]");
    const closeButton = statusSheet.querySelector("[data-status-close]");
    const closeStatus = (restoreFocus = true) => {
      if (statusSheet.hidden) return;
      statusSheet.hidden = true;
      statusButton.setAttribute("aria-expanded", "false");
      document.body.classList.remove("sheet-open");
      document.removeEventListener("keydown", onStatusKeydown);
      if (restoreFocus) statusButton.focus();
    };
    function onStatusKeydown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeStatus();
        return;
      }
      trapTab(statusSheet, event);
    }
    statusButton.addEventListener("click", () => {
      statusSheet.hidden = false;
      statusButton.setAttribute("aria-expanded", "true");
      document.body.classList.add("sheet-open");
      document.addEventListener("keydown", onStatusKeydown);
      closeButton?.focus();
    });
    closeButton?.addEventListener("click", () => closeStatus());
    statusSheet.addEventListener("click", (event) => {
      if (panel && panel.contains(event.target)) return;
      closeStatus();
    });
  }

  // --- Slim safety banner --------------------------------------------------
  // On phones each safety banner stays on one line with a More/Less control.
  document.querySelectorAll(".safety-banner").forEach((banner) => {
    const text = banner.querySelector(":scope > span");
    if (!text) return;
    text.classList.add("safety-banner__text");
    if (banner.querySelector("[data-safety-toggle]")) return;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "safety-toggle";
    button.dataset.safetyToggle = "";
    button.setAttribute("aria-expanded", "false");
    button.textContent = "More";
    banner.append(button);
  });
  document.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    const toggle = target.closest("[data-safety-toggle]");
    if (!toggle) return;
    const banner = toggle.closest(".safety-banner");
    if (!banner) return;
    const expanded = banner.classList.toggle("is-expanded");
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.textContent = expanded ? "Less" : "More";
  });

  // --- Sticky Buy/Sell bar and read-only ticket sheet ---------------------
  // The ticket stays read-only. The bar opens the existing trade plan or
  // signal card in a bottom sheet so a phone thumb can reach it.
  const tradeBar = document.querySelector("[data-trade-bar]");
  const orderSheet = document.getElementById("order-sheet");
  const ticket = document.querySelector(".order-ticket");
  if (tradeBar && orderSheet && ticket) {
    const panel = orderSheet.querySelector("[data-order-panel]");
    const slot = orderSheet.querySelector("[data-order-slot]");
    const note = orderSheet.querySelector("[data-order-note]");
    const sideButtons = [...orderSheet.querySelectorAll("[data-order-side]")];
    const closeButton = orderSheet.querySelector("[data-order-close]");
    let ticketHome = null;
    let returnFocus = null;

    const moveTicketIntoSheet = () => {
      if (ticket.parentElement === slot) return;
      ticketHome = { parent: ticket.parentElement, next: ticket.nextSibling };
      ticket.classList.add("order-ticket--sheet");
      slot.append(ticket);
    };
    const moveTicketHome = () => {
      if (!ticketHome || ticket.parentElement !== slot) return;
      ticketHome.parent.insertBefore(ticket, ticketHome.next);
      ticket.classList.remove("order-ticket--sheet");
      ticketHome = null;
    };
    const closeOrder = (restoreFocus = true) => {
      if (orderSheet.hidden) return;
      orderSheet.hidden = true;
      document.body.classList.remove("sheet-open");
      document.removeEventListener("keydown", onOrderKeydown);
      moveTicketHome();
      if (restoreFocus && returnFocus && typeof returnFocus.focus === "function") returnFocus.focus();
      returnFocus = null;
    };
    function onOrderKeydown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeOrder();
        return;
      }
      trapTab(orderSheet, event);
    }
    const setSide = (side) => {
      sideButtons.forEach((button) => {
        button.setAttribute("aria-pressed", String(button.dataset.orderSide === side));
      });
      if (note) {
        note.textContent = `Read-only ${side.toLowerCase()} side view. This sheet does not place an order. Manual entry stays on Positions & Execution.`;
      }
    };
    const openOrder = (side, origin) => {
      returnFocus = origin || document.activeElement;
      moveTicketIntoSheet();
      setSide(side);
      orderSheet.hidden = false;
      document.body.classList.add("sheet-open");
      document.addEventListener("keydown", onOrderKeydown);
      closeButton?.focus();
    };
    const syncBar = () => {
      const show = phone.matches;
      tradeBar.hidden = !show;
      document.body.classList.toggle("has-trade-bar", show);
      if (!show) closeOrder(false);
    };
    tradeBar.addEventListener("click", (event) => {
      const button = event.target instanceof Element ? event.target.closest("[data-trade-ticket]") : null;
      if (!button) return;
      openOrder(button.dataset.tradeTicket, button);
    });
    sideButtons.forEach((button) => button.addEventListener("click", () => setSide(button.dataset.orderSide)));
    closeButton?.addEventListener("click", () => closeOrder());
    orderSheet.addEventListener("click", (event) => {
      if (panel && panel.contains(event.target)) return;
      closeOrder();
    });
    if (phone.addEventListener) phone.addEventListener("change", syncBar);
    else if (phone.addListener) phone.addListener(syncBar);
    window.addEventListener("resize", syncBar);
    syncBar();
  }
})();
