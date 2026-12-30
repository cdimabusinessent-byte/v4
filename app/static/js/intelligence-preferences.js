/* Calendar reminder preferences for Market Intelligence. */
(() => {
  "use strict";

  const load = async () => {
    try {
      const data = await window.BeaconApi.request("/api/intelligence/preferences");
      const events = document.getElementById("reminder-events");
      const anomalies = document.getElementById("reminder-anomalies");
      const importance = document.getElementById("reminder-importance");
      const lead = document.getElementById("reminder-lead");
      if (events) events.checked = Boolean(data.notify_events);
      if (anomalies) anomalies.checked = Boolean(data.notify_anomalies);
      if (importance && data.min_importance) importance.value = data.min_importance;
      if (lead && data.reminder_lead_minutes) lead.value = data.reminder_lead_minutes;
    } catch (error) {
      // Leave defaults in place if preferences cannot load.
    }
  };

  const save = async () => {
    const result = document.getElementById("reminder-result");
    const payload = {
      notify_events: Boolean(document.getElementById("reminder-events")?.checked),
      notify_anomalies: Boolean(document.getElementById("reminder-anomalies")?.checked),
      min_importance: document.getElementById("reminder-importance")?.value || "high",
      reminder_lead_minutes: Number(document.getElementById("reminder-lead")?.value || 60),
    };
    try {
      await window.BeaconApi.request("/api/intelligence/preferences", {
        method: "POST",
        body: payload,
        write: true,
      });
      if (result) result.textContent = "Reminder preferences saved.";
    } catch (error) {
      if (result) result.textContent = error?.message || "Could not save reminders.";
    }
  };

  const start = () => {
    const button = document.getElementById("reminder-save");
    if (button) button.addEventListener("click", save);
    load();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
