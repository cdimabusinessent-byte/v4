/* Offline and session-expired states. Actions are never replayed automatically. */
(() => {
  "use strict";

  const netBanner = document.querySelector("#net-banner");
  const sessionBanner = document.querySelector("#session-banner");
  const sessionLink = document.querySelector("[data-session-signin]");
  function lockActions(flag) {
    document.querySelectorAll("button[data-action]").forEach((button) => {
      // A button that is disabled on purpose stays disabled; a busy one is mid-request.
      if (button.disabled && button.getAttribute("aria-busy") !== "true") return;
      button.dataset[flag] = "true";
      button.disabled = true;
    });
  }

  function unlockActions(flag) {
    document.querySelectorAll("button[data-action]").forEach((button) => {
      if (button.dataset[flag] !== "true") return;
      delete button.dataset[flag];
      if (button.dataset.lockedByOffline !== "true" && button.dataset.lockedBySession !== "true") button.disabled = false;
    });
  }

  function showOffline() {
    if (netBanner) netBanner.hidden = false;
    lockActions("lockedByOffline");
    document.querySelectorAll("button[data-action]").forEach((button) => {
      if (button.dataset.lockedByOffline === "true") button.title = "Unavailable while offline.";
    });
  }

  function hideOffline() {
    if (netBanner) netBanner.hidden = true;
    document.querySelectorAll("button[data-action]").forEach((button) => {
      if (button.dataset.lockedByOffline === "true") button.removeAttribute("title");
    });
    unlockActions("lockedByOffline");
  }

  function showSessionExpired() {
    if (sessionBanner) {
      sessionBanner.hidden = false;
      if (sessionLink) {
        const next = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        sessionLink.href = `/login?next=${encodeURIComponent(next)}`;
      }
    }
    lockActions("lockedBySession");
  }

  function notice(text) {
    const region = document.querySelector("#toast-region");
    if (!region) return;
    const node = document.createElement("div");
    node.className = "toast";
    node.setAttribute("role", "status");
    node.textContent = text;
    region.append(node);
    setTimeout(() => node.remove(), 4500);
  }

  // Block form submits while offline so nothing half-sends or fails silently.
  document.addEventListener("submit", (event) => {
    if (navigator.onLine !== false) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    notice("No connection. This form was not sent.");
  }, true);

  window.addEventListener("beacon:offline-blocked", (event) => notice(event.detail?.message || "No connection."));

  netBanner?.querySelector("[data-net-retry]")?.addEventListener("click", () => window.location.reload());

  window.addEventListener("offline", showOffline);
  window.addEventListener("online", hideOffline);
  window.addEventListener("beacon:session-expired", showSessionExpired);

  if (navigator.onLine === false) showOffline();
})();
