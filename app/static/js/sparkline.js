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
    var svg = '<svg viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="none" aria-hidden="true">' +
      '<polyline points="' + points + '" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>' +
      '</svg>';
    el.innerHTML = svg;
  }

  function renderInline(el) {
    var raw = el.getAttribute("data-values") || "";
    var values = raw.split(/[,\s]+/).map(function (v) { return parseFloat(v); }).filter(function (n) { return !isNaN(n); });
    draw(el, values);
  }

  function fetchSeries(el, symbol) {
    fetch("/api/market/candles?symbol=" + encodeURIComponent(symbol) + "&limit=24", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data || !Array.isArray(data.candles)) return;
        var closes = data.candles.map(function (c) { return parseFloat(c.close); }).filter(function (n) { return !isNaN(n); });
        draw(el, closes);
      })
      .catch(function () { /* leave empty on failure */ });
  }

  function init() {
    document.querySelectorAll(".sparkline[data-values]").forEach(renderInline);
    document.querySelectorAll(".sparkline[data-symbol]").forEach(function (el) {
      fetchSeries(el, el.getAttribute("data-symbol"));
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
