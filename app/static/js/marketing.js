/* Beacon marketing site: header scroll state, mobile menu, metric counters.
   Kept small and dependency free, and it never touches the product shell. */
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

  var toggle = document.getElementById("nav-toggle");
  var menu = document.getElementById("mobile-menu");
  if (toggle && menu) {
    var closeMenu = function () {
      menu.hidden = true;
      toggle.setAttribute("aria-expanded", "false");
    };
    toggle.addEventListener("click", function () {
      var open = menu.hidden;
      menu.hidden = !open;
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    menu.addEventListener("click", function (event) {
      if (event.target.closest("a")) {
        closeMenu();
      }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !menu.hidden) {
        closeMenu();
        toggle.focus();
      }
    });
    window.addEventListener("resize", function () {
      if (window.innerWidth > 900 && !menu.hidden) {
        closeMenu();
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
