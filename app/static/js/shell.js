(() => {
  "use strict";

  // --- Account menu and sign-out (UI-5) -----------------------------------
  const menuButton = document.querySelector("#account-menu-button");
  const dropdown = document.querySelector("#account-menu-dropdown");

  const closeMenu = () => {
    if (!dropdown || !menuButton) return;
    dropdown.hidden = true;
    menuButton.setAttribute("aria-expanded", "false");
  };

  if (menuButton && dropdown) {
    menuButton.addEventListener("click", (event) => {
      event.stopPropagation();
      const open = dropdown.hidden;
      dropdown.hidden = !open;
      menuButton.setAttribute("aria-expanded", String(open));
    });
    document.addEventListener("click", (event) => {
      if (!event.target.closest(".account-menu")) closeMenu();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeMenu();
    });
  }

  document.querySelectorAll("#sign-out-button, [data-sign-out]").forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await window.BeaconApi.request("/api/auth/logout", { method: "POST", write: true });
      } catch (_error) {
        // The cookie is gone server-side either way after logout. Clear
        // the browser copy and go to sign-in regardless.
      } finally {
        sessionStorage.removeItem("beacon.csrfToken");
        sessionStorage.removeItem("beacon.returnTo");
        window.location.assign("/login");
      }
    });
  });

  // --- System health sheet (UI-5) -----------------------------------------
  const healthButton = document.querySelector("#system-health-button");
  const healthDialog = document.querySelector("#system-health-dialog");
  const healthResult = document.querySelector("#system-health-result");

  if (healthButton && healthDialog && healthResult) {
    const show = (text, isError) => {
      healthResult.textContent = text;
      healthResult.classList.add("is-visible");
      healthResult.classList.toggle("is-error", Boolean(isError));
    };

    const loadHealth = async () => {
      show("Loading…", false);
      try {
        const health = await window.BeaconApi.request("/api/ui/workspaces/administration");
        const system = health.system_health || health.system || {};
        const state = system.emergency_halt
          ? "Entry halt is active. New exposure is blocked; protective exits remain available."
          : system.can_place_live_orders
            ? "Live execution is armed. Capital-impacting actions may reach the broker."
            : system.live_armed
              ? "Live execution is armed, but dry run is on, so no live orders are placed."
              : "Live execution is disarmed. No control exceptions are active.";
        const lines = [
          state,
          `Environment: ${system.environment || "—"}`,
          `Mode: ${system.execution_mode || "—"}`,
          `Database: ${system.database_dialect || "—"} (${system.database_ready ? "ready" : "not ready"})`,
          `Reconciliation: ${system.reconciliation_status || "—"}`,
          `Last cycle: ${system.last_cycle || "—"}`,
          `Last error: ${system.last_error || "—"}`,
        ];
        show(lines.join(" · "), false);
      } catch (error) {
        show(`System health could not be loaded. ${error.message || "Try again."}`, true);
      }
    };

    healthButton.addEventListener("click", () => {
      if (typeof healthDialog.showModal === "function") healthDialog.showModal();
      else healthDialog.setAttribute("open", "");
      void loadHealth();
    });
  }
})();
