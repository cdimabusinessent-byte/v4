/* Notification preference center for the Account page. */
(() => {
  "use strict";

  const load = async () => {
    try {
      const data = await window.BeaconApi.request("/api/me/notification-preferences");
      const muted = new Set(Array.isArray(data.muted_categories) ? data.muted_categories : []);
      document.querySelectorAll("[data-notice-category]").forEach((box) => {
        box.checked = !muted.has(box.dataset.noticeCategory);
      });
      const start = document.getElementById("quiet-start");
      const end = document.getElementById("quiet-end");
      const digest = document.getElementById("digest-frequency");
      if (start) start.value = data.quiet_hours_start == null ? "" : String(data.quiet_hours_start);
      if (end) end.value = data.quiet_hours_end == null ? "" : String(data.quiet_hours_end);
      if (digest && data.digest_frequency) digest.value = data.digest_frequency;
    } catch (error) {
      // Keep defaults if preferences cannot load.
    }
  };

  const save = async () => {
    const result = document.getElementById("notice-pref-result");
    const muted = [];
    document.querySelectorAll("[data-notice-category]").forEach((box) => {
      if (!box.checked) muted.push(box.dataset.noticeCategory);
    });
    const startValue = document.getElementById("quiet-start")?.value;
    const endValue = document.getElementById("quiet-end")?.value;
    const payload = {
      muted_categories: muted,
      quiet_hours_start: startValue === "" ? null : Number(startValue),
      quiet_hours_end: endValue === "" ? null : Number(endValue),
      digest_frequency: document.getElementById("digest-frequency")?.value || "off",
    };
    try {
      await window.BeaconApi.request("/api/me/notification-preferences", {
        method: "POST",
        body: payload,
        write: true,
      });
      if (result) result.textContent = "Notification preferences saved.";
    } catch (error) {
      if (result) result.textContent = error?.message || "Could not save preferences.";
    }
  };

  const start = () => {
    const button = document.getElementById("notice-pref-save");
    if (button) button.addEventListener("click", save);
    load();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
