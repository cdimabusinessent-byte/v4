/* Offline and session-expired states. Actions are never replayed automatically. */
(() => {
  "use strict";

  const netBanner = document.querySelector("#net-banner");
  const sessionBanner = document.querySelector("#session-banner");
  const sessionLink = document.querySelector("[data-session-signin]");
  const actions = () => document.querySelectorAll("button[data-action]");
  const freshness = document.querySelector("[data-freshness]");
  const recheckTargets = () => document.querySelectorAll("[data-recheck]");
  let rechecking = false;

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
    if (freshness) freshness.hidden = true;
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

  // Tables are refreshed by their id, or by their order when they have none.
  // A table with row controls keeps its own event handlers, so it is left alone.
  function refreshTables(fresh) {
    const freshTables = [...fresh.querySelectorAll("table.data-table")];
    let changed = false;
    document.querySelectorAll("table.data-table").forEach((table, index) => {
      if (table.querySelector("tbody button, tbody input, tbody select, tbody textarea")) return;
      const byId = table.id ? fresh.querySelector(`table.data-table[id="${table.id.replace(/"/g, '')}"]`) : null;
      const source = byId || freshTables[index];
      const body = table.querySelector("tbody");
      const sourceBody = source?.querySelector("tbody");
      if (!body || !sourceBody || body.innerHTML === sourceBody.innerHTML) return;
      body.innerHTML = sourceBody.innerHTML;
      changed = true;
    });
    if (changed && window.BeaconTables?.refresh) window.BeaconTables.refresh();
    return changed;
  }

  function stamp(text) {
    if (!freshness) return;
    freshness.textContent = text;
    freshness.hidden = false;
  }

  // After reconnect, re-read the current page with a safe GET. Only the nodes
  // marked data-recheck change, so form text, focus and scroll stay untouched.
  // Nothing is written here: this is a read, never a replay of an action.
  async function recheckPage() {
    if (rechecking || !recheckTargets().length) return;
    rechecking = true;
    const checkedAt = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    try {
      const response = await fetch(`${window.location.pathname}${window.location.search}`, {
        headers: { Accept: "text/html" },
        cache: "no-store",
        credentials: "same-origin",
      });
      if (response.status === 401) {
        stamp("Session expired. Sign in to refresh the data.");
        showSessionExpired();
        return;
      }
      if (!response.ok) {
        stamp(`Connection restored. Page data could not be refreshed at ${checkedAt}.`);
        return;
      }
      const fresh = new DOMParser().parseFromString(await response.text(), "text/html");
      let changed = false;
      recheckTargets().forEach((node) => {
        const source = fresh.querySelector(`[data-recheck="${node.dataset.recheck}"]`);
        if (!source || source.innerHTML === node.innerHTML) return;
        node.innerHTML = source.innerHTML;
        node.classList.remove("is-refreshed");
        void node.offsetWidth;
        node.classList.add("is-refreshed");
        changed = true;
      });
      const tablesChanged = refreshTables(fresh);
      stamp(`Page data checked at ${checkedAt}. ${changed || tablesChanged ? "Values refreshed." : "No changes."}`);
    } catch (error) {
      stamp(`Connection restored. Page data could not be refreshed at ${checkedAt}.`);
    } finally {
      rechecking = false;
    }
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
  window.addEventListener("online", () => {
    hideOffline();
    void recheckPage();
  });
  window.addEventListener("beacon:session-expired", showSessionExpired);
  netBanner?.querySelector("[data-net-retry]")?.addEventListener("click", () => window.location.reload());

  if (navigator.onLine === false) showOffline();
})();
