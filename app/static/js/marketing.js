/* Beacon marketing site: header scroll state, phone menu sheet, dashboard
   detail toggle, metric counters, analytics fold, and auto-swipe for the
   phone strips.
   Kept small and dependency free, and it never touches the product shell. */
(function () {
  "use strict";

  /* One open collapsible at a time: opening a collapsible closes the
     ones that are open. Every collapsible below registers here. */
  var collapsibleEntries = [];
  var registerCollapsible = function (entry) {
    collapsibleEntries.push(entry);
    return entry;
  };
  var closeOtherCollapsibles = function (keepEntry) {
    collapsibleEntries.forEach(function (entry) {
      if (entry !== keepEntry && entry.isOpen()) {
        entry.close();
      }
    });
  };

  var header = document.getElementById("site-header");
  if (header) {
    var setScrolled = function () {
      header.classList.toggle("is-scrolled", window.scrollY > 8);
    };
    setScrolled();
    window.addEventListener("scroll", setScrolled, { passive: true });
  }

  /* Phone menu: a full sheet with large rows, so a link is easy to hit with a
     thumb. Escape, the close button, the scrim and any link all close it. */
  var toggle = document.getElementById("nav-toggle");
  var menu = document.getElementById("mobile-menu");
  if (toggle && menu) {
    var closeButton = menu.querySelector(".menu-sheet__close");
    var openMenu = function () {
      menu.hidden = false;
      toggle.setAttribute("aria-expanded", "true");
      document.body.classList.add("menu-open");
      if (closeButton) {
        closeButton.focus();
      }
    };
    var closeMenu = function (returnFocus) {
      menu.hidden = true;
      toggle.setAttribute("aria-expanded", "false");
      document.body.classList.remove("menu-open");
      if (returnFocus) {
        toggle.focus();
      }
    };
    toggle.addEventListener("click", function () {
      if (menu.hidden) {
        openMenu();
      } else {
        closeMenu(true);
      }
    });
    menu.addEventListener("click", function (event) {
      if (event.target.closest("a")) {
        closeMenu(false);
        return;
      }
      if (event.target.closest("[data-menu-close]")) {
        closeMenu(true);
      }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !menu.hidden) {
        closeMenu(true);
      }
    });
    window.addEventListener("resize", function () {
      if (window.innerWidth > 900 && !menu.hidden) {
        closeMenu(false);
      }
    });
  }

  /* Dashboard preview: on a phone the card is long, so the chart and the metric
     cards stay open and the rest waits behind one button. On a wide screen
     every panel shows and the button stays hidden. */
  var detail = document.getElementById("dash-detail");
  var detailToggle = document.getElementById("dash-toggle");
  var detailLabel = document.getElementById("dash-toggle-label");
  if (detail && detailToggle) {
    var dashEntry = null;
    var setExpanded = function (expanded) {
      detail.setAttribute("data-collapsed", expanded ? "false" : "true");
      detailToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      if (detailLabel) {
        detailLabel.textContent = expanded ? "Hide strategy detail" : "Show strategy detail";
      }
    };
    var matchWidth = function () {
      if (window.innerWidth <= 640) {
        if (detailToggle.hidden) {
          detailToggle.hidden = false;
          setExpanded(false);
        }
      } else if (!detailToggle.hidden) {
        detailToggle.hidden = true;
        setExpanded(true);
      }
    };
    dashEntry = registerCollapsible({
      isOpen: function () {
        return !detailToggle.hidden && detailToggle.getAttribute("aria-expanded") === "true";
      },
      close: function () {
        setExpanded(false);
      }
    });
    detailToggle.addEventListener("click", function () {
      var expanded = detailToggle.getAttribute("aria-expanded") !== "true";
      if (expanded) {
        closeOtherCollapsibles(dashEntry);
      }
      setExpanded(expanded);
    });
    matchWidth();
    window.addEventListener("resize", matchWidth);
  }

  /* Section 7 starts folded on a screen with JavaScript. This code shows
     the toggle button and folds the charts. Without JavaScript the button
     stays hidden and the charts stay visible. */
  var analyticsToggle = document.getElementById("analytics-toggle");
  var analyticsDetail = document.getElementById("analytics-detail");
  var analyticsHead = document.getElementById("analytics-head");
  var analyticsLabel = document.getElementById("analytics-toggle-label");
  if (analyticsToggle && analyticsDetail && analyticsHead) {
    analyticsHead.hidden = false;
    analyticsToggle.setAttribute("aria-expanded", "false");
    analyticsDetail.hidden = true;
    if (analyticsLabel) {
      analyticsLabel.textContent = "Show research detail";
    }
    var analyticsEntry = registerCollapsible({
      isOpen: function () {
        return !analyticsDetail.hidden;
      },
      close: function () {
        analyticsToggle.setAttribute("aria-expanded", "false");
        analyticsDetail.hidden = true;
        if (analyticsLabel) {
          analyticsLabel.textContent = "Show research detail";
        }
      }
    });
    analyticsToggle.addEventListener("click", function () {
      var expanded = analyticsToggle.getAttribute("aria-expanded") !== "true";
      if (expanded) {
        closeOtherCollapsibles(analyticsEntry);
      }
      analyticsToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      analyticsDetail.hidden = !expanded;
      if (analyticsLabel) {
        analyticsLabel.textContent = expanded ? "Hide research detail" : "Show research detail";
      }
    });
  }

  /* Pricing table: only the key rows show at first (price, limits and
     live execution) on desktop and phone. The rest waits behind one
     button. The server sends every row, so without JavaScript nothing
     is hidden. */
  var priceTable = document.querySelector(".price-table");
  var priceMore = document.getElementById("price-table-more");
  var priceToggle = document.getElementById("price-table-toggle");
  var priceLabel = document.getElementById("price-table-toggle-label");
  if (priceTable && priceMore && priceToggle) {
    priceTable.setAttribute("data-compact", "");
    priceTable.setAttribute("data-expanded", "false");
    priceMore.hidden = false;
    priceToggle.setAttribute("aria-expanded", "false");
    if (priceLabel) {
      priceLabel.textContent = "Show all plan features";
    }
    var priceEntry = registerCollapsible({
      isOpen: function () {
        return priceTable.getAttribute("data-expanded") === "true";
      },
      close: function () {
        priceToggle.setAttribute("aria-expanded", "false");
        priceTable.setAttribute("data-expanded", "false");
        if (priceLabel) {
          priceLabel.textContent = "Show all plan features";
        }
      }
    });
    priceToggle.addEventListener("click", function () {
      var expanded = priceToggle.getAttribute("aria-expanded") !== "true";
      if (expanded) {
        closeOtherCollapsibles(priceEntry);
      }
      priceToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      priceTable.setAttribute("data-expanded", expanded ? "true" : "false");
      if (priceLabel) {
        priceLabel.textContent = expanded ? "Show key rows only" : "Show all plan features";
      }
    });
  }

  /* FAQ accordion (brief section 13): buttons with aria-expanded. With
     JavaScript the answers start closed. Only one stays open at
     a time; without it every answer stays
     visible, so no content hides behind a dead button. */
  var faqButtons = document.querySelectorAll(".faq-button");
  if (faqButtons.length) {
    faqButtons.forEach(function (button) {
      var panel = document.getElementById(button.getAttribute("aria-controls"));
      if (!panel) {
        return;
      }
      button.setAttribute("aria-expanded", "false");
      panel.hidden = true;
      var faqEntry = registerCollapsible({
        isOpen: function () {
          return !panel.hidden;
        },
        close: function () {
          button.setAttribute("aria-expanded", "false");
          panel.hidden = true;
        }
      });
      button.addEventListener("click", function () {
        var expanded = button.getAttribute("aria-expanded") !== "true";
        if (expanded) {
          closeOtherCollapsibles(faqEntry);
        }
        button.setAttribute("aria-expanded", expanded ? "true" : "false");
        panel.hidden = !expanded;
      });
    });
  }

  /* Risk and MetaTrader 5 sections start folded. With JavaScript this
     shows the button and hides the detail. Without JavaScript the
     button stays hidden and the detail stays visible. */
  var foldSection = function (headId, toggleId, detailId, labelId, showText, hideText) {
    var head = document.getElementById(headId);
    var toggle = document.getElementById(toggleId);
    var detail = document.getElementById(detailId);
    var label = document.getElementById(labelId);
    if (!head || !toggle || !detail) {
      return;
    }
    head.hidden = false;
    toggle.setAttribute("aria-expanded", "false");
    detail.hidden = true;
    if (label) {
      label.textContent = showText;
    }
    var sectionEntry = registerCollapsible({
      isOpen: function () {
        return !detail.hidden;
      },
      close: function () {
        toggle.setAttribute("aria-expanded", "false");
        detail.hidden = true;
        if (label) {
          label.textContent = showText;
        }
      }
    });
    toggle.addEventListener("click", function () {
      var expanded = toggle.getAttribute("aria-expanded") !== "true";
      if (expanded) {
        closeOtherCollapsibles(sectionEntry);
      }
      toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      detail.hidden = !expanded;
      if (label) {
        label.textContent = expanded ? hideText : showText;
      }
    });
  };
  foldSection("risk-head", "risk-toggle", "risk-detail", "risk-toggle-label", "Show risk management detail", "Hide risk management detail");
  foldSection("mt5-head", "mt5-toggle", "mt5-detail", "mt5-toggle-label", "Show MetaTrader 5 detail", "Hide MetaTrader 5 detail");

  /* Team section: the management preview starts folded, like the
     risk and MetaTrader 5 sections above. */
  foldSection("team-head", "team-toggle", "team-detail", "team-toggle-label", "Show team and workspace detail", "Hide team and workspace detail");

  /* Auto-swipe: on a phone the Platform cards, the lifecycle stages, the
     trust cards and the pricing cards sit in a swipe strip.
     The pricing table does not move; it stays collapsed. This
     moves the strip on its own every few seconds.
     It stops when the user touches it, when the tab is hidden, when the
     strip is off screen, and when the user asks for less motion. */
  var strips = document.querySelectorAll(".feature-grid, .lifecycle-rail, .trust-grid, .price-grid");
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reduceMotion && strips.length) {
    var timers = [];
    var startStrip = function (strip) {
      if (strip.dataset.autoStopped === "true") {
        return;
      }
      var timer = window.setInterval(function () {
        if (document.hidden || strip.dataset.autoStopped === "true") {
          return;
        }
        var rect = strip.getBoundingClientRect();
        if (rect.bottom < 0 || rect.top > window.innerHeight) {
          return;
        }
        var max = strip.scrollWidth - strip.clientWidth;
        if (max <= 4) {
          return;
        }
        var next = strip.scrollLeft + Math.max(240, strip.clientWidth * 0.82);
        if (next >= max - 4) {
          next = 0;
        }
        strip.scrollTo({ left: next, behavior: "smooth" });
      }, 3400);
      timers.push(timer);
    };
    strips.forEach(function (strip) {
      strip.addEventListener("pointerdown", function () {
        strip.dataset.autoStopped = "true";
      }, { passive: true });
      strip.addEventListener("touchstart", function () {
        strip.dataset.autoStopped = "true";
      }, { passive: true });
      startStrip(strip);
    });
    window.addEventListener("resize", function () {
      if (window.innerWidth > 640) {
        timers.forEach(function (timer) { window.clearInterval(timer); });
        timers = [];
        strips.forEach(function (strip) { strip.scrollLeft = 0; });
      }
    });
  }


  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var counters = document.querySelectorAll("[data-count]");
  var format = function (value, prefix, decimals) {
    var text = value.toLocaleString("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals
    });
    return (prefix || "") + text;
  };

  counters.forEach(function (node) {
    var target = parseFloat(node.getAttribute("data-count"));
    var prefix = node.getAttribute("data-prefix") || "";
    var decimals = parseInt(node.getAttribute("data-decimals") || "0", 10);
    if (!isFinite(target)) {
      return;
    }
    if (reduce) {
      node.textContent = format(target, prefix, decimals);
      return;
    }
    var start = null;
    var duration = 1100;
    var step = function (now) {
      if (start === null) {
        start = now;
      }
      var progress = Math.min((now - start) / duration, 1);
      var eased = 1 - Math.pow(1 - progress, 3);
      node.textContent = format(target * eased, prefix, decimals);
      if (progress < 1) {
        requestAnimationFrame(step);
      }
    };
    requestAnimationFrame(step);
  });
})();
