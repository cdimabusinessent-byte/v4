/* Signal dashboard: change the pair and queue a "Remind me" push notification. */
(() => {
  "use strict";

  const form = document.querySelector("#signal-pair-form");
  const select = document.querySelector("#signal-pair");
  const timeframeSelect = document.querySelector("#signal-timeframe");
  const remind = document.querySelector("[data-signal-remind]");
  const result = document.querySelector("#signal-result");

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
    result.scrollIntoView({ block: "center" });
  };

  if (form && select) {
    select.addEventListener("change", () => form.submit());
  }
  if (form && timeframeSelect) {
    timeframeSelect.addEventListener("change", () => form.submit());
  }

  if (remind) {
    remind.addEventListener("click", async () => {
      const symbol = (select && select.value) || remind.dataset.symbol || "";
      if (!symbol) {
        say("Choose a pair first.", true);
        return;
      }
      const timeframe =
        (timeframeSelect && timeframeSelect.value) || remind.dataset.timeframe || "";
      remind.disabled = true;
      try {
        const answer = await window.BeaconApi.request("/api/signal-dashboard/remind", {
          method: "POST",
          body: JSON.stringify({ symbol, timeframe }),
        });
        say(answer.message || "Reminder queued.");
      } catch (error) {
        say(error.message || "The reminder could not be sent.", true);
      } finally {
        remind.disabled = false;
      }
    });
  }
})();
