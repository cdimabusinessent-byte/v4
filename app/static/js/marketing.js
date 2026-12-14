/* Beacon marketing site: header scroll state, phone menu sheet, dashboard
   detail toggle, metric counters. Kept small and dependency free, and it never
   touches the product shell. */
(function () {
  "use strict";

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
    detailToggle.addEventListener("click", function () {
      setExpanded(detailToggle.getAttribute("aria-expanded") !== "true");
    });
    matchWidth();
    window.addEventListener("resize", matchWidth);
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
