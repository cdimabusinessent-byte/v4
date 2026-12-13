(() => {
  "use strict";
  const form = document.querySelector("#incident-form");
  const result = document.querySelector("#incident-result");
  if (!form || !result) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    result.textContent = "Recording durable event…";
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
      form.reset();
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return;
      result.classList.remove("is-plan-error");
      result.textContent = error.message;
    }
  });
})();
