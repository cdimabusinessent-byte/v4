/* Signal dashboard: change the pair and queue a "Remind me" push notification. */
(() => {
  "use strict";

  const form = document.querySelector("#signal-pair-form");
  const select = document.querySelector("#signal-pair");
  const timeframeSelect = document.querySelector("#signal-timeframe");
  const remind = document.querySelector("[data-signal-remind]");
  const result = document.querySelector("#signal-result");

  const fvgCheck = document.querySelector("#fvg-check");
  const fvgToggle = document.querySelector("#fvg-toggle");
  const fvgStatus = document.querySelector("#fvg-status");
  const fvgResult = document.querySelector("#fvg-result");

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
    result.scrollIntoView({ block: "center" });
  };

  const fvgSay = (text, isError) => {
    if (!fvgResult) return;
    fvgResult.textContent = text;
    fvgResult.classList.add("is-visible");
    fvgResult.classList.toggle("is-error", Boolean(isError));
  };

  const setFvgToggleLabel = (enabled) => {
    if (!fvgToggle) return;
    fvgToggle.textContent = "FVG execution: " + (enabled ? "On" : "Off");
    fvgToggle.dataset.enabled = enabled ? "1" : "0";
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

  // Load initial FVG execution state.
  (async () => {
    try {
      const answer = await window.BeaconApi.request("/api/fvg-sell-setup/execution");
      setFvgToggleLabel(Boolean(answer.enabled));
    } catch (e) {
      setFvgToggleLabel(false);
    }
  })();

  if (fvgCheck) {
    fvgCheck.addEventListener("click", async () => {
      const symbol = (select && select.value) || fvgCheck.dataset.symbol || "";
      if (!symbol) {
        fvgSay("Choose a pair first.", true);
        return;
      }
      fvgCheck.disabled = true;
      try {
        const answer = await window.BeaconApi.request(
          "/api/fvg-sell-setup/check?symbol=" + encodeURIComponent(symbol)
        );
        const setup = Boolean(answer.setup);
        if (fvgStatus) fvgStatus.textContent = setup ? "Setup detected." : "No setup.";
        fvgSay(setup ? "FVG sell setup detected." : "No FVG sell setup right now.");
      } catch (error) {
        fvgSay(error.message || "Could not check setup.", true);
      } finally {
        fvgCheck.disabled = false;
      }
    });
  }

  if (fvgToggle) {
    fvgToggle.addEventListener("click", async () => {
      const enabled = fvgToggle.dataset.enabled !== "1";
      fvgToggle.disabled = true;
      try {
        const answer = await window.BeaconApi.request("/api/fvg-sell-setup/execution", {
          method: "POST",
          body: JSON.stringify({ enabled }),
        });
        setFvgToggleLabel(Boolean(answer.enabled));
        fvgSay("FVG execution " + (answer.enabled ? "enabled." : "disabled."));
      } catch (error) {
        fvgSay(error.message || "Could not toggle execution.", true);
      } finally {
        fvgToggle.disabled = false;
      }
    });
  }
})();