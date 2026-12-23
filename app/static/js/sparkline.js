(function () {
  "use strict";

  function render(el) {
    var raw = el.getAttribute("data-values") || el.getAttribute("data-sparkline") || "";
    var values = raw.split(/[,\s]+/).map(function (v) { return parseFloat(v); }).filter(function (n) { return !isNaN(n); });
    if (!values.length) return;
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

  function init() {
    var nodes = document.querySelectorAll(".sparkline[data-values], .sparkline[data-sparkline]");
    nodes.forEach(render);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
