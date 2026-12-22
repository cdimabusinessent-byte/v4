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
})();
