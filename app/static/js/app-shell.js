(() => {
  const result = (id, value, isError = false) => {
    const node = document.querySelector(id); if (!node) return;
    node.textContent = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    node.classList.add("is-visible"); node.classList.toggle("is-error", isError);
  };
  const toast = (message) => {
    const region = document.querySelector("#toast-region"); if (!region) return;
    const node = document.createElement("div"); node.className = "toast"; node.setAttribute("role", "status"); node.textContent = message;
    region.append(node); setTimeout(() => node.remove(), 4500);
  };
  async function guarded(button, action) {
    if (!button) return;
    button.disabled = true; button.setAttribute("aria-busy", "true");
    try { await action(); } catch (error) { result(button.dataset.result || "#global-result", `${error.message}\nReference: ${new Date().toISOString()}`, true); }
    finally {
      button.removeAttribute("aria-busy");
      // Keep the lock if offline or an expired session disabled the button meanwhile.
      if (button.dataset.lockedByOffline !== "true" && button.dataset.lockedBySession !== "true") button.disabled = false;
    }
  }
  document.querySelectorAll("[data-action=run-cycle]").forEach((button) => button.addEventListener("click", () => guarded(button, async () => {
    const payload = await BeaconApi.request("/api/tenant/commands", { method: "POST", body: { command_type: "RUN_CYCLE" } }); result(button.dataset.result, payload); toast("Strategy cycle queued for this tenant's isolated worker.");
  })));
  document.querySelectorAll("[data-action=auto-trading]").forEach((button) => button.addEventListener("click", () => guarded(button, async () => {
    const enabled = button.dataset.enabled === "true";
    if (enabled && !(await BeaconConfirm({ heading: "Start automation", detail: "This starts scheduled strategy evaluation. Live execution remains governed by backend arming and risk controls.", phrase: "START" }))) return;
    const payload = await BeaconApi.request("/api/tenant/commands", { method: "POST", body: { command_type: "SET_AUTOMATION", enabled } }); result(button.dataset.result, payload); location.reload();
  })));
  document.querySelectorAll("[data-action=emergency-halt]").forEach((button) => button.addEventListener("click", () => guarded(button, async () => {
    const enabled = button.dataset.enabled === "true";
    const reason = document.querySelector("#emergency-reason")?.value.trim();
    if (!reason) throw new Error("A reason is required for every emergency-control change.");
    if (!enabled && !(await BeaconConfirm({ heading: "Release entry halt", detail: "Confirm health and reconciliation before allowing new risk.", phrase: "RELEASE", danger: true }))) return;
    const payload = await BeaconApi.request("/api/tenant/commands", { method: "POST", body: { command_type: "EMERGENCY_HALT", enabled, reason } }); result(button.dataset.result, payload); location.reload();
  })));
  document.querySelectorAll("[data-action=manage-positions]").forEach((button) => button.addEventListener("click", () => guarded(button, async () => {
    const confirmation = await BeaconConfirm({ heading: "Evaluate position management", detail: "Broker amendments or protective exits may be submitted for the exact displayed tickets.", phrase: "MANAGE", danger: true, requireReason: true });
    if (!confirmation) return;
    const broker_tickets = (button.dataset.tickets || "").split(",").map((item) => item.trim()).filter(Boolean);
    result(button.dataset.result, await BeaconApi.request("/api/positions/manage", { method: "POST", body: { broker_tickets, reason: confirmation.reason } }));
  })));
  document.querySelectorAll("[data-action=save-pairs]").forEach((button) => button.addEventListener("click", () => guarded(button, async () => {
    const symbols = [...document.querySelectorAll("[data-pair-checkbox]:checked")].map((item) => item.value);
    result(button.dataset.result, await BeaconApi.request("/api/tenant/commands", { method: "POST", body: { command_type: "SET_PAIRS", symbols } }));
  })));
  document.querySelectorAll("[data-volume-adjust]").forEach((button) => button.addEventListener("click", () => guarded(button, async () => {
    const symbol = button.dataset.symbol; const output = document.querySelector(`[data-volume-value="${symbol}"]`);
    const current = Number(output.textContent); const volume_lots = Math.max(.01, current + (button.dataset.volumeAdjust === "up" ? .01 : -.01));
    await BeaconApi.request("/api/tenant/commands", { method: "POST", body: { command_type: "SET_VOLUME", symbol, volume_lots } }); output.textContent = volume_lots.toFixed(2);
  })));
  document.querySelectorAll("[data-action=save-overlap]").forEach((button) => button.addEventListener("click", () => guarded(button, async () => {
    const disabled = button.dataset.disabled !== "true";
    result(button.dataset.result, await BeaconApi.request("/api/settings/pro-analysis-overlap", { method: "POST", body: JSON.stringify({ disabled }) })); location.reload();
  })));
  window.refreshStatus = async () => {
    // The offline banner covers the state; do not log a fetch error for it.
    if (navigator.onLine === false) return;
    try {
      const payload = await BeaconApi.request("/api/tenant/runtime");
      document.querySelectorAll("[data-last-run]").forEach((node) => { node.textContent = payload.last_run || "Never"; });
      document.querySelectorAll("[data-last-error]").forEach((node) => { node.textContent = payload.last_error || "None"; });
      document.querySelectorAll("[data-next-check]").forEach((node) => { node.textContent = payload.auto_trading_enabled ? "Scheduled" : "Automation stopped"; });
    } catch (error) { document.querySelectorAll("[data-last-error]").forEach((node) => { node.textContent = error.message; }); }
  };
  void refreshStatus();
  setInterval(refreshStatus, 30000);
})();
