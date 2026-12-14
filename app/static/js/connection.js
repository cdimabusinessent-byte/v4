/* Offline and session-expired states. Actions are never replayed automatically. */
(() => {
  "use strict";

  const netBanner = document.querySelector("#net-banner");
  const sessionBanner = document.querySelector("#session-banner");
  const sessionLink = document.querySelector("[data-session-signin]");
  const locked = new Set();

  function lockActions(flag) {
    document.querySelectorAll("button[data-action]").forEach((button) => {
      if (button.disabled) return;
      button.disabled = true;
      button.dataset[flag] = "true";
      locked.add(button);
    });
  }

  function unlockActions(flag) {
    locked.forEach((button) => {
      if (button.dataset[flag] !== "true") return;
      button.disabled = false;
      delete button.dataset[flag];
      locked.delete(button);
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

  netBanner?.querySelector("[data-net-retry]")?.addEventListener("click", () => window.location.reload());

  window.addEventListener("offline", showOffline);
  window.addEventListener("online", hideOffline);
  window.addEventListener("beacon:session-expired", showSessionExpired);

  if (navigator.onLine === false) showOffline();
})();
