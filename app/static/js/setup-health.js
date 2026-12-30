(() => {
  "use strict";

  const load = async () => {
    const card = document.getElementById("setup-health-card");
    if (!card) return;
    try {
      const data = await window.BeaconApi.request("/api/mt5/profiles");
      const items = Array.isArray(data.items) ? data.items : [];
      const active = data.active_profile;
      const okCount = items.filter((item) => item.last_connection_ok === true).length;
      card.replaceChildren();
      const summary = document.createElement("p");
      summary.textContent =
        "Encrypted storage: " + (data.encryption_ready ? "ready" : "missing") +
        ". Saved profiles: " + items.length +
        ". Active profile: " + (active ? active.label + " (" + active.server + ")" : "none") +
        ". Passed last test: " + okCount + " of " + items.length + ".";
      card.appendChild(summary);
    } catch (error) {
      card.replaceChildren();
      const message = document.createElement("p");
      message.className = "muted";
      message.textContent = "Could not load setup health.";
      card.appendChild(message);
    }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", load);
  } else {
    load();
  }
})();
