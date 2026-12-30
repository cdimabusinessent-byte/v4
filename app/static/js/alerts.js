/* Alerts center: mark read, snooze one hour, and save muted categories. */
(() => {
  "use strict";

  const root = document.querySelector("[data-alerts]");
  const result = document.querySelector("#alerts-result");
  if (!root) return;

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
  };

  const post = (path, body) => window.BeaconApi.request(path, { method: "POST", body });

  root.addEventListener("click", async (event) => {
    const snoozeButton = event.target.closest("[data-alert-snooze]");
    if (snoozeButton) {
      snoozeButton.disabled = true;
      try {
        const minutes = Number(snoozeButton.getAttribute("data-snooze-minutes") || "60");
        await post("/api/me/notifications/snooze", {
          notification_id: Number(snoozeButton.getAttribute("data-alert-snooze")),
          minutes,
        });
        say("Alert snoozed for 1 hour.");
        window.setTimeout(() => window.location.reload(), 600);
      } catch (error) {
        snoozeButton.disabled = false;
        say(error.message || "Could not snooze the alert.", true);
      }
      return;
    }
    const readButton = event.target.closest("[data-alert-read]");
    if (readButton) {
      readButton.disabled = true;
      try {
        await post("/api/me/notifications/read", {
          notification_id: Number(readButton.getAttribute("data-alert-read")),
        });
        say("Alert marked read.");
        window.setTimeout(() => window.location.reload(), 600);
      } catch (error) {
        readButton.disabled = false;
        say(error.message || "Could not mark the alert read.", true);
      }
      return;
    }
    const readAll = event.target.closest("[data-alerts-read-all]");
    if (readAll) {
      readAll.disabled = true;
      try {
        await post("/api/me/notifications/read-all", {});
        say("All alerts marked read.");
        window.setTimeout(() => window.location.reload(), 600);
      } catch (error) {
        readAll.disabled = false;
        say(error.message || "Could not mark all alerts read.", true);
      }
    }
  });

  const builderResult = document.querySelector("#alert-builder-result");
  const builderSay = (text, isError) => {
    if (!builderResult) return;
    builderResult.textContent = text;
    builderResult.classList.add("is-visible");
    builderResult.classList.toggle("is-error", Boolean(isError));
  };

  const ruleForm = document.querySelector("#alert-rule-form");
  if (ruleForm) {
    ruleForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const values = new FormData(ruleForm);
      const channels = [...ruleForm.querySelectorAll("#alert-rule-channels option:checked")].map((option) => option.value);
      let condition = {};
      const rawCondition = String(values.get("condition") || "").trim();
      if (rawCondition) {
        try {
          condition = JSON.parse(rawCondition);
        } catch (error) {
          builderSay("Condition must be valid JSON.", true);
          return;
        }
      }
      const button = ruleForm.querySelector("button[type=submit]");
      if (button) button.disabled = true;
      try {
        await window.BeaconApi.request("/api/me/alert-rules", {
          method: "POST",
          body: {
            name: String(values.get("name") || "").trim(),
            alert_type: String(values.get("alert_type") || "price").trim(),
            symbol: String(values.get("symbol") || "").trim() || null,
            condition,
            channels: channels.length ? channels : ["in_app"],
          },
          write: true,
        });
        builderSay("Alert rule created.");
        window.setTimeout(() => window.location.reload(), 600);
      } catch (error) {
        builderSay(error.message || "Could not create the alert rule.", true);
      } finally {
        if (button) button.disabled = false;
      }
    });
  }

  root.addEventListener("click", async (event) => {
    const deleteButton = event.target.closest("[data-alert-rule-delete]");
    if (!deleteButton) return;
    deleteButton.disabled = true;
    try {
      await window.BeaconApi.request(
        "/api/me/alert-rules/" + encodeURIComponent(deleteButton.getAttribute("data-alert-rule-delete")),
        { method: "DELETE", write: true }
      );
      builderSay("Alert rule deleted.");
      window.setTimeout(() => window.location.reload(), 600);
    } catch (error) {
      deleteButton.disabled = false;
      builderSay(error.message || "Could not delete the alert rule.", true);
    }
  });

  const form = document.querySelector("#alert-preferences-form");
  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const muted = [...form.querySelectorAll("[data-mute-category]:checked")].map(
      (box) => box.value
    );
    const button = form.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    try {
      await post("/api/me/notification-preferences", { muted_categories: muted });
      say("Alert preferences saved.");
    } catch (error) {
      say(error.message || "Could not save alert preferences.", true);
    } finally {
      if (button) button.disabled = false;
    }
  });
})();
