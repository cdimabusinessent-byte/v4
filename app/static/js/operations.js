(() => {
  "use strict";
  const form = document.querySelector("#incident-form");
  const result = document.querySelector("#incident-result");
  if (!form || !result) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    result.textContent = "Recording durable event…";
    result.classList.add("is-visible");
    result.classList.remove("is-error");
    try {
      const response = await window.BeaconApi.request("/api/operations/events", {
        method: "POST",
        write: true,
        body: {
          category: document.querySelector("#incident-category").value,
          severity: document.querySelector("#incident-severity").value,
          message: document.querySelector("#incident-message").value,
          details: { source: "institutional-ui" },
        },
      });
      result.textContent = `Event ${response.id} recorded with ${response.severity} severity.`;
      result.classList.add("is-visible");
      result.classList.remove("is-error");
      form.reset();
    } catch (error) {
      result.classList.add("is-visible", "is-error");
      if (!window.BeaconPlanError || !window.BeaconPlanError.render(result, error)) result.textContent = error.message;
    }
  });

  // --- Incident timeline filters and search --------------------------------
  const timeline = document.getElementById("incident-timeline");
  if (timeline) {
    const items = [...timeline.querySelectorAll("[data-timeline-item]")];
    const empty = document.getElementById("incident-timeline-empty");
    const filterButtons = [...document.querySelectorAll("[data-incident-filter]")];
    const search = document.querySelector("[data-incident-search]");
    let activeFilter = "all";
    let query = "";
    const matches = (item) => {
      const severity = (item.dataset.severity || "").toUpperCase();
      const status = (item.dataset.status || "").toUpperCase();
      if (activeFilter === "open" && status !== "OPEN") return false;
      if (activeFilter === "resolved" && status === "OPEN") return false;
      if (activeFilter === "critical" && !["CRITICAL", "ERROR"].includes(severity)) return false;
      if (activeFilter === "warning" && severity !== "WARNING") return false;
      if (query && !item.textContent.toLowerCase().includes(query)) return false;
      return true;
    };
    const apply = () => {
      let visible = 0;
      items.forEach((item) => {
        item.hidden = !matches(item);
        if (!item.hidden) visible += 1;
      });
      if (empty) empty.hidden = visible > 0 || items.length === 0;
    };
    filterButtons.forEach((button) => {
      button.addEventListener("click", () => {
        activeFilter = button.dataset.incidentFilter || "all";
        filterButtons.forEach((other) => {
          const active = other === button;
          other.classList.toggle("is-active", active);
          other.setAttribute("aria-pressed", active ? "true" : "false");
        });
        apply();
      });
    });
    if (search) search.addEventListener("input", () => { query = search.value.trim().toLowerCase(); apply(); });
    apply();
  }
})();
