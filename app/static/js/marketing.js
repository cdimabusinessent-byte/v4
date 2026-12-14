/* Beacon marketing site: header scroll state, phone menu sheet, dashboard
   detail toggle, metric counters, analytics fold, and auto-swipe for the
   phone strips.
   Kept small and dependency free, and it never touches the product shell. */
(function () {
  "use strict";

  /* Mark that JavaScript runs, before anything else. The phone-home CSS
     rule hides the middle sections only under this class. Without
     JavaScript the class never appears, so all sections stay visible. */
  document.body.classList.add("js-mobile-home");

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
    analyticsToggle.addEventListener("click", function () {
      var expanded = analyticsToggle.getAttribute("aria-expanded") !== "true";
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
    priceToggle.addEventListener("click", function () {
      var expanded = priceToggle.getAttribute("aria-expanded") !== "true";
      priceToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      priceTable.setAttribute("data-expanded", expanded ? "true" : "false");
      if (priceLabel) {
        priceLabel.textContent = expanded ? "Show key rows only" : "Show all plan features";
      }
    });
  }

  /* FAQ accordion (brief section 13): buttons with aria-expanded. With
     JavaScript the answers start closed; without it every answer stays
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
      button.addEventListener("click", function () {
        var expanded = button.getAttribute("aria-expanded") !== "true";
        button.setAttribute("aria-expanded", expanded ? "true" : "false");
        panel.hidden = !expanded;
      });
    });
  }

  /* Auto-swipe: on a phone the Platform cards and the lifecycle stages sit
     in a swipe strip. This moves the strip on its own every few seconds.
     It stops when the user touches it, when the tab is hidden, when the
     strip is off screen, and when the user asks for less motion. */
  var strips = document.querySelectorAll(".feature-grid, .lifecycle-rail");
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

  /* Phone home: on a narrow screen only the hero, the final call to
     action and the footer show at first. The middle sections stay in
     the page but hidden by the phone CSS rule. An Explore button shows
     them all. The page does not scroll by itself; the user scrolls
     down by hand. On a wide screen this code does nothing; the
     buttons keep their normal link action. */
  var exploreButtons = document.querySelectorAll("#hero-explore, #cta-explore");
  var heroSection = document.querySelector(".hero-m");
  if (exploreButtons.length && heroSection) {
    var phoneHome = window.matchMedia && window.matchMedia("(max-width: 640px)");
    var showFullPage = function () {
      if (document.body.classList.contains("mobile-full")) {
        return;
      }
      document.body.classList.add("mobile-full");
      exploreButtons.forEach(function (button) {
        button.setAttribute("aria-expanded", "true");
      });
    };
    exploreButtons.forEach(function (button) {
      button.setAttribute("aria-expanded", "false");
      button.setAttribute("aria-controls", "features");
      button.addEventListener("click", function (event) {
        if (!phoneHome || !phoneHome.matches) {
          return;
        }
        event.preventDefault();
        showFullPage();
      });
    });
    if (phoneHome) {
      if (typeof phoneHome.addEventListener === "function") {
        phoneHome.addEventListener("change", function () {
          if (!phoneHome.matches && document.body.classList.contains("mobile-full")) {
            document.body.classList.remove("mobile-full");
            exploreButtons.forEach(function (button) {
              button.setAttribute("aria-expanded", "false");
            });
          }
        });
      }
    }
    if (window.location.hash && window.location.hash.length > 1) {
      var hashTarget = document.getElementById(window.location.hash.slice(1));
      if (hashTarget && hashTarget !== heroSection) {
        showFullPage();
      }
    }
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
