/* Trade management settings: save the exit plan values. */
(() => {
  "use strict";

  const form = document.querySelector("#trading-settings-form");
  const result = document.querySelector("#trading-settings-result");
  if (!form || !result) return;

  const say = (text, isError) => {
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
    result.scrollIntoView({ block: "center" });
  };

  const numberValue = (id) => {
    const node = document.querySelector(id);
    return node ? Number(node.value) : NaN;
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    const payload = {
      use_auto_exit_plan: Boolean(document.querySelector("#use-auto-exit-plan")?.checked),
      break_even_r: numberValue("#break-even-r"),
      partial_target_r: numberValue("#partial-target-r"),
      partial_fraction: numberValue("#partial-fraction"),
      trailing_distance_r: numberValue("#trailing-distance-r"),
      maximum_holding_minutes: numberValue("#maximum-holding-minutes"),
      trailing_mode: document.querySelector("#trailing-mode")?.value || "r",
      trend_break_exit_enabled: Boolean(document.querySelector("#trend-break-exit")?.checked),
    };
    try {
      const answer = await window.BeaconApi.request("/api/trading-settings", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      say(answer.message || "Saved.", false);
    } catch (error) {
      say(error.message || "Could not save the settings.", true);
    } finally {
      if (button) button.disabled = false;
    }
  });
})();
