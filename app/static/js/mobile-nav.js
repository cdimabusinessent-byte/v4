(() => {
  const tab = document.querySelector("#more-tab");
  const sheet = document.querySelector("#more-sheet");
  if (!tab || !sheet) return;
  const panel = sheet.querySelector("[data-sheet-panel]");
  const closeButton = sheet.querySelector("[data-more-close]");

  const items = () => sheet.querySelectorAll("a, button");

  function open() {
    sheet.hidden = false;
    tab.setAttribute("aria-expanded", "true");
    document.body.classList.add("sheet-open");
    closeButton?.focus();
    document.addEventListener("keydown", onKeydown);
  }

  function close(restoreFocus = true) {
    sheet.hidden = true;
    tab.setAttribute("aria-expanded", "false");
    document.body.classList.remove("sheet-open");
    document.removeEventListener("keydown", onKeydown);
    if (restoreFocus) tab.focus();
  }

  function onKeydown(event) {
    if (event.key === "Escape") {
      event.preventDefault();
      close();
      return;
    }
    if (event.key !== "Tab") return;
    // Keep keyboard focus inside the sheet while it is open.
    const focusable = [...items()].filter((node) => node.offsetParent !== null);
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

  tab.setAttribute("aria-expanded", "false");
  tab.addEventListener("click", () => (sheet.hidden ? open() : close()));

  closeButton?.addEventListener("click", () => close());

  sheet.addEventListener("click", (event) => {
    if (!panel || panel.contains(event.target)) return;
    close();
  });
})();
