(function () {
  "use strict";

  function draw(el, values) {
    if (!values || !values.length) return;
    var w = 64, h = 20, pad = 2;
    var min = Math.min.apply(null, values);
    var max = Math.max.apply(null, values);
    var range = (max - min) || 1;
    var step = values.length > 1 ? (w - pad * 2) / (values.length - 1) : 0;
    var points = values.map(function (v, i) {
      var x = pad + i * step;
      var y = h - pad - ((v - min) / range) * (h - pad * 2);
      return x.toFixed(1) + "," + y.toFixed(1);
    }).join(" ");
    var area = '';
    if (el.classList && el.classList.contains('sparkline--area')) {
      var first = values.length ? (pad + ',' + (h - pad)) : '';
      var last = values.length ? (pad + (values.length - 1) * step).toFixed(1) + ',' + (h - pad) : '';
      area = '<polygon points="' + first + ' ' + points + ' ' + last + '" fill="currentColor" fill-opacity="0.16" stroke="none"/>';
    }
    var svg = '<svg viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="none" aria-hidden="true">' +
      area +
      '<polyline points="' + points + '" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>' +
      '</svg>';
    el.innerHTML = svg;
  }

  function init() {
    var nodes = Array.prototype.slice.call(document.querySelectorAll(".sparkline[data-symbol]"));
    if (!nodes.length) return;
    var symbols = [];
    var seen = {};
    nodes.forEach(function (el) {
      var s = el.getAttribute("data-symbol");
      if (s && !seen[s]) { seen[s] = true; symbols.push(s); }
    });
    if (!symbols.length) return;
    fetch("/api/market/candles-batch?symbols=" + encodeURIComponent(symbols.join(",")) + "&limit=12", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data || !data.results) return;
        nodes.forEach(function (el) {
          var s = el.getAttribute("data-symbol");
          var candles = data.results[s];
          if (!Array.isArray(candles)) return;
          var closes = candles.map(function (c) { return parseFloat(c.close); }).filter(function (n) { return !isNaN(n); });
          draw(el, closes);
        });
      })
      .catch(function () { /* leave sparklines empty on failure */ });
  }

  function schedule() {
    if (typeof window.requestIdleCallback === "function") {
      window.requestIdleCallback(init, { timeout: 2000 });
    } else {
      setTimeout(init, 0);
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", schedule);
  } else {
    schedule();
  }
})();
