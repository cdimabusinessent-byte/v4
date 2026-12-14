/* Offline and session-expired states. Actions are never replayed automatically. */
(() => {
  "use strict";

  const netBanner = document.querySelector("#net-banner");
  const sessionBanner = document.querySelector("#session-banner");
  const sessionLink = document.querySelector("[data-session-signin]");
  const actions = () => document.querySelectorAll("button[data-action]");

  // One lock reason per button: "offline" or "session". An expired session wins,
  // because reconnecting must not re-enable actions that need a new sign-in.
  function lockActions(reason) {
    actions().forEach((button) => {
      if (button.dataset.lockedBy) {
        if (reason !== "session" || button.dataset.lockedBy === "session") return;
        button.dataset.lockedBy = "session";
        button.removeAttribute("title");
        return;
      }
      // A button that is disabled on purpose stays disabled; a busy one is mid-request.
      if (button.disabled && button.getAttribute("aria-busy") !== "true") return;
      button.dataset.lockedBy = reason;
      button.disabled = true;
    });
  }

  function unlockActions(reason) {
    actions().forEach((button) => {
      if (button.dataset.lockedBy !== reason) return;
      delete button.dataset.lockedBy;
      button.disabled = false;
    });
  }

  function showOffline() {
    if (netBanner) netBanner.hidden = false;
    lockActions("offline");
    actions().forEach((button) => {
      if (button.dataset.lockedBy === "offline") button.title = "Unavailable while offline.";
    });
  }

  function hideOffline() {
    if (netBanner) netBanner.hidden = true;
    actions().forEach((button) => {
      if (button.dataset.lockedBy === "offline") button.removeAttribute("title");
    });
    unlockActions("offline");
  }

  function showSessionExpired() {
    if (sessionBanner) {
      sessionBanner.hidden = false;
      if (sessionLink) {
        const next = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        sessionLink.href = `/login?next=${encodeURIComponent(next)}`;
      }
    }
    lockActions("session");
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
  window.addEventListener("offline", showOffline);
  window.addEventListener("online", hideOffline);
  window.addEventListener("beacon:session-expired", showSessionExpired);
  netBanner?.querySelector("[data-net-retry]")?.addEventListener("click", () => window.location.reload());

  if (navigator.onLine === false) showOffline();
})();
