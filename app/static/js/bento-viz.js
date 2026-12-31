(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var SWATCHES = ["var(--blue)", "var(--green)", "var(--amber)", "var(--red)", "var(--neutral)", "var(--focus)"];

  function svgEl(name, attrs) {
    var node = document.createElementNS(SVG_NS, name);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        node.setAttribute(key, attrs[key]);
      });
    }
    return node;
  }

  function parseSegments(raw) {
    if (!raw) return [];
    return raw.split(",").map(function (part) {
      var bits = part.split(":");
      var label = (bits[0] || "").trim();
      var value = parseFloat(bits[1]);
      return { label: label, value: isNaN(value) ? 0 : Math.max(0, value) };
    }).filter(function (item) { return item.label && item.value >= 0; });
  }

  function renderDonut(el) {
    if (el.getAttribute("data-bento-rendered") === "true") return;
    var segments = parseSegments(el.getAttribute("data-bento-donut"));
    if (!segments.length) return;
    var total = segments.reduce(function (sum, item) { return sum + item.value; }, 0);
    if (!(total > 0)) return;

    var size = 92;
    var radius = 34;
    var circumference = 2 * Math.PI * radius;
    var svg = svgEl("svg", { viewBox: "0 0 " + size + " " + size, role: "img" });

    var track = svgEl("circle", {
      cx: size / 2,
      cy: size / 2,
      r: radius,
      fill: "none",
      stroke: "var(--surface-2)",
      "stroke-width": 13
    });
    svg.appendChild(track);

    var offset = 0;
    segments.forEach(function (item, index) {
      var share = item.value / total;
      var segment = svgEl("circle", {
        cx: size / 2,
        cy: size / 2,
        r: radius,
        fill: "none",
        stroke: SWATCHES[index % SWATCHES.length],
        "stroke-width": 13,
        "stroke-dasharray": (share * circumference).toFixed(2) + " " + circumference.toFixed(2),
        "stroke-dashoffset": (-offset * circumference).toFixed(2),
        transform: "rotate(-90 " + (size / 2) + " " + (size / 2) + ")"
      });
      var title = svgEl("title");
      title.textContent = item.label + ": " + item.value.toFixed(2) + " (" + (share * 100).toFixed(1) + "%)";
      segment.appendChild(title);
      svg.appendChild(segment);
      offset += share;
    });

    el.appendChild(svg);
    el.setAttribute("data-bento-rendered", "true");
  }

  function init() {
    var nodes = Array.prototype.slice.call(document.querySelectorAll("[data-bento-donut]"));
    nodes.forEach(renderDonut);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
