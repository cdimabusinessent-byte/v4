(() => {
  "use strict";

  // Phone layout: turn the top-level sections of a signed-in page into
  // one-at-a-time screens behind a horizontal tab strip. This keeps pages
  // short on a phone. On desktop, and without JavaScript or CSS, every
  // section still shows in the page flow.
  const page = document.querySelector("main.page");
  if (!page) return;

  const phone = window.matchMedia("(max-width: 767px)");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const scrollBehavior = () => (reduceMotion.matches ? "auto" : "smooth");
  const IGNORE_TAGS = new Set(["SCRIPT", "STYLE", "TEMPLATE", "LINK", "NOSCRIPT"]);
  const SKIP = ".page-heading, .mobile-restriction, .desktop-restricted-note, .config-warning, #global-result, .screen-tabs";

  const isShown = (el) => {
    if (el.hasAttribute("hidden")) return false;
    return window.getComputedStyle(el).display !== "none";
  };

  const labelOf = (el) => {
    const explicit = (el.getAttribute("data-mobile-title") || "").trim();
    if (explicit) return explicit;
    const heading = el.querySelector(".panel-title, h2, h3");
    if (!heading) return "";
    return heading.textContent.replace(/\s+/g, " ").trim();
  };

  // A page may group its sections inside one root (for a desktop grid shell).
  // Fall back to the page itself when no root is present.
  const root = page.querySelector("[data-mobile-screens-root]") || page;
  const groups = [];
  let current = null;
  Array.from(root.children).forEach((el) => {
    if (IGNORE_TAGS.has(el.tagName)) return;
    if (el.matches(SKIP)) return;
    if (!isShown(el)) return;
    const label = labelOf(el);
    if (label || !current) {
      current = { label: label || (groups.length === 0 ? "Overview" : "More"), members: [] };
      groups.push(current);
    }
    current.members.push(el);
  });

  if (groups.length < 2) return;

  const nav = document.createElement("nav");
  nav.className = "screen-tabs";
  nav.setAttribute("aria-label", "Page sections");
  nav.hidden = true;

  let activeIndex = 0;

  function select(index) {
    activeIndex = index;
    groups.forEach((group, i) => {
      const on = i === index;
      group.members.forEach((el) => {
        if (on) el.removeAttribute("hidden");
        else el.setAttribute("hidden", "");
      });
      group.button.setAttribute("aria-pressed", on ? "true" : "false");
    });
    const button = groups[index].button;
    if (nav.scrollWidth > nav.clientWidth + 1) {
      nav.scrollTo({ left: Math.max(0, button.offsetLeft - 18), behavior: scrollBehavior() });
    }
  }

  groups.forEach((group, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "screen-tab";
    button.textContent = group.label;
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => {
      select(index);
      if (window.scrollY > 70) window.scrollTo({ top: 0, behavior: scrollBehavior() });
    });
    nav.appendChild(button);
    group.button = button;
  });

  const heading = root.querySelector(":scope > .page-heading") || page.querySelector(":scope > .page-heading");
  if (heading) heading.insertAdjacentElement("afterend", nav);
  else page.prepend(nav);

  const groupIndexFor = (target) => {
    if (!target) return -1;
    return groups.findIndex((group) =>
      group.members.some((el) => el === target || el.contains(target))
    );
  };

  const hashIndex = () => {
    const id = decodeURIComponent(window.location.hash.replace(/^#/, ""));
    if (!id) return 0;
    const index = groupIndexFor(document.getElementById(id));
    return index >= 0 ? index : 0;
  };

  function syncTop() {
    const topbar = document.querySelector(".topbar");
    if (topbar) page.style.setProperty("--screen-tabs-top", topbar.offsetHeight + "px");
  }

  function activate() {
    page.classList.add("mobile-screens-ready");
    nav.hidden = false;
    syncTop();
    select(hashIndex());
  }

  function deactivate() {
    page.classList.remove("mobile-screens-ready");
    nav.hidden = true;
    groups.forEach((group) => group.members.forEach((el) => el.removeAttribute("hidden")));
  }

  function apply() {
    if (phone.matches) activate();
    else deactivate();
  }

  if (phone.addEventListener) phone.addEventListener("change", apply);
  else if (phone.addListener) phone.addListener(apply);
  window.addEventListener("resize", syncTop);
  window.addEventListener("load", syncTop);
  window.addEventListener("hashchange", () => {
    if (phone.matches && page.classList.contains("mobile-screens-ready")) select(hashIndex());
  });
  page.addEventListener("click", (event) => {
    if (!phone.matches) return;
    const link = event.target.closest ? event.target.closest('a[href^="#"]') : null;
    if (!link) return;
    const id = decodeURIComponent(link.getAttribute("href").slice(1));
    const index = groupIndexFor(id && document.getElementById(id));
    if (index >= 0) select(index);
  });

  apply();
})();
