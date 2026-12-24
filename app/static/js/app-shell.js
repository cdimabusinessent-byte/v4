(() => {
  "use strict";

  // --- Human messages (UI-2, step 2) -------------------------------------
  // The browser shows what the server says. It humanises case and
  // underscores only. It never computes a new value.
  const human = (value) => String(value == null ? "" : value).replaceAll("_", " ").toLowerCase();
  const humanTitle = (value) => {
    const words = human(value).split(" ").filter(Boolean);
    return words.map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ");
  };
  const formatTime = (value) => {
    if (!value) return "";
    const when = new Date(value);
    if (Number.isNaN(when.getTime())) return String(value).replace("T", " ").slice(0, 19);
    return when.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  };

  const nodeFor = (selector) => (typeof selector === "string" ? document.querySelector(selector) : selector);

  // Show the success line for a few seconds before the reload. An instant
  // reload hides it, so the user never reads what happened.
  const reloadAfterMessage = (node) => {
    nodeFor(node)?.scrollIntoView({ block: "center" });
    window.setTimeout(() => window.location.reload(), 3000);
  };

  // Show text only. Never JSON. The panel keeps its class contract so
  // plan-error.js can still replace it with the locked panel.
  const showText = (selector, text, isError = false) => {
    const node = nodeFor(selector);
    if (!node) return;
    node.textContent = text;
    node.classList.add("is-visible");
    node.classList.toggle("is-error", Boolean(isError));
  };

  const toast = (message) => {
    const region = document.querySelector("#toast-region");
    if (!region) return;
    const node = document.createElement("div");
    node.className = "toast";
    node.setAttribute("role", "status");
    node.textContent = message;
    region.append(node);
    setTimeout(() => node.remove(), 4500);
  };

  // A command answer looks like {id, command_type, status, created_at}.
  // The receipt line names the action, the state, the number, and the time.
  const commandReceipt = (payload, verb) => {
    if (!payload || typeof payload !== "object" || payload.id == null) return null;
    const type = payload.command_type ? humanTitle(payload.command_type) : verb;
    const state = payload.status ? human(payload.status) : "queued";
    const when = formatTime(payload.created_at);
    const tail = when ? ` · queued ${when}` : "";
    return `${type} ${state} · command #${payload.id}${tail}`;
  };

  const showError = (selector, error) => {
    const node = nodeFor(selector);
    if (window.BeaconPlanError && window.BeaconPlanError.render(node, error)) return;
    if (window.BeaconReauth && window.BeaconReauth.onUnauthorized(error)) {
      showText(selector, "Your session ended. Sign in in the sheet to continue.", true);
      return;
    }
    const ref = error && error.requestId ? ` · Reference ${error.requestId}` : ` · Reference ${new Date().toISOString()}`;
    const retry = error && error.status === 429 ? "The server asked you to wait before you try again." : "";
    showText(selector, `${error.message || "The request failed."}${retry ? " " + retry : ""}${ref}`, true);
  };

  // --- One in-flight action per panel (UI-2, step 5) ----------------------
  // The panel is the closest .panel ancestor, else the button's row, else
  // the page. Every button in that panel waits until the request ends.
  const panelFor = (button) => button.closest(".panel") || button.parentElement || document.body;
  async function guarded(button, action) {
    if (!button) return;
    const panel = panelFor(button);
    const controls = [...panel.querySelectorAll("button, a.btn, input, select, textarea")];
    const wasDisabled = new Map(controls.map((c) => [c, c.disabled]));
    controls.forEach((c) => { c.disabled = true; });
    panel.setAttribute("aria-busy", "true");
    button.setAttribute("aria-busy", "true");
    try {
      await action();
    } catch (error) {
      showError(button.dataset.result || "#global-result", error);
    } finally {
      // Restore the panel controls, but keep any lock the connection layer
      // set meanwhile (offline or an expired session).
      controls.forEach((c) => {
        if (c === button) {
          c.disabled = Boolean(wasDisabled.get(c)) || Boolean(c.dataset.lockedBy);
        } else {
          c.disabled = Boolean(wasDisabled.get(c));
        }
      });
      panel.removeAttribute("aria-busy");
      button.removeAttribute("aria-busy");
    }
  }

  // Wrap a plain click handler so a second click while busy does nothing.
  const bindGuarded = (selector, handler) => {
    document.querySelectorAll(selector).forEach((button) => {
      button.addEventListener("click", () => guarded(button, () => handler(button)));
    });
  };

  // --- Command receipts (UI-2, step 3) ------------------------------------
  // Last 5 commands for this tenant, from the durable list. The receipt
  // survives a reload because it is read back, not remembered.
  const receiptList = document.querySelector("[data-command-receipts]");
  async function refreshReceipts() {
    if (!receiptList) return;
    try {
      const answer = await BeaconApi.request("/api/tenant/commands?limit=5");
      const items = Array.isArray(answer && answer.items) ? answer.items : [];
      receiptList.replaceChildren();
      if (!items.length) {
        const empty = document.createElement("li");
        empty.className = "muted";
        empty.textContent = "No commands yet. A command you send will appear here with its state.";
        receiptList.append(empty);
        return;
      }
      for (const item of items) {
        const row = document.createElement("li");
        row.className = "attention-item";
        row.dataset.severity = item.status === "FAILED" ? "ERROR" : item.status === "COMPLETED" ? "INFO" : "WARNING";
        const badge = document.createElement("span");
        badge.className = "badge badge--" + (item.status === "FAILED" ? "failed" : item.status === "COMPLETED" ? "healthy" : "pending");
        badge.textContent = item.status || "Queued";
        const text = document.createElement("span");
        const when = formatTime(item.created_at);
        const err = item.error ? ` · ${item.error}` : "";
        text.textContent = `${item.command_type ? humanTitle(item.command_type) : "Command"} · command #${item.id}${when ? " · " + when : ""}${err}`;
        row.append(badge, text);
        receiptList.append(row);
      }
    } catch (_error) {
      // The receipt panel is a read path. A failed read must not overwrite
      // the scheduler line, and must not claim a value it did not get.
      if (!receiptList.children.length) {
        const row = document.createElement("li");
        row.className = "muted";
        row.textContent = "The command list could not be loaded. Send a command and its receipt will show here.";
        receiptList.append(row);
      }
    }
  }

  // --- Actions -------------------------------------------------------------
  bindGuarded("[data-action=run-cycle]", async (button) => {
    const payload = await BeaconApi.request("/api/tenant/commands", { method: "POST", idempotencyKey: "run-cycle", body: { command_type: "RUN_CYCLE" } });
    const line = commandReceipt(payload, "Cycle queued");
    showText(button.dataset.result, line || "Cycle queued for this tenant's isolated worker.");
    toast(line || "Strategy cycle queued for this tenant's isolated worker.");
    await refreshReceipts();
    await refreshStatus();
  });

  bindGuarded("[data-action=auto-trading]", async (button) => {
    const enabled = button.dataset.enabled === "true";
    if (enabled && !(await BeaconConfirm({ heading: "Start automation", detail: "This starts scheduled strategy evaluation. Live execution remains governed by backend arming and risk controls.", phrase: "START" }))) return;
    const payload = await BeaconApi.request("/api/tenant/commands", { method: "POST", idempotencyKey: "auto-trading-" + enabled, body: { command_type: "SET_AUTOMATION", enabled } });
    const line = commandReceipt(payload, enabled ? "Automation start queued" : "Automation stop queued");
    showText(button.dataset.result, line || (enabled ? "Automation start queued." : "Automation stop queued."));
    toast(line || (enabled ? "Automation start queued." : "Automation stop queued."));
    await refreshReceipts();
    reloadAfterMessage(button.dataset.result);
  });

  bindGuarded("[data-action=emergency-halt]", async (button) => {
    const enabled = button.dataset.enabled === "true";
    const reason = document.querySelector("#emergency-reason")?.value.trim();
    if (!reason) throw new Error("A reason is required for every emergency-control change.");
    if (!enabled && !(await BeaconConfirm({ heading: "Release entry halt", detail: "Confirm health and reconciliation before allowing new risk.", phrase: "RELEASE", danger: true }))) return;
    const payload = await BeaconApi.request("/api/tenant/commands", { method: "POST", idempotencyKey: "emergency-halt-" + enabled, body: { command_type: "EMERGENCY_HALT", enabled, reason } });
    const line = commandReceipt(payload, enabled ? "Entry halt queued" : "Entry halt release queued");
    showText(button.dataset.result, line || (enabled ? "Entry halt queued." : "Entry halt release queued."));
    toast(line || (enabled ? "Entry halt queued." : "Entry halt release queued."));
    await refreshReceipts();
    reloadAfterMessage(button.dataset.result);
  });

  bindGuarded("[data-action=manage-positions]", async (button) => {
    const confirmation = await BeaconConfirm({ heading: "Evaluate position management", detail: "Broker amendments or protective exits may be submitted for the exact displayed tickets.", phrase: "MANAGE", danger: true, requireReason: true });
    if (!confirmation) return;
    const broker_tickets = (button.dataset.tickets || "").split(",").map((item) => item.trim()).filter(Boolean);
    const payload = await BeaconApi.request("/api/positions/manage", { method: "POST", idempotencyKey: "manage-positions", body: { broker_tickets, reason: confirmation.reason } });
    const count = payload && typeof payload.count === "number" ? payload.count : broker_tickets.length;
    const audit = payload && payload.audit_event_id ? ` · audit #${payload.audit_event_id}` : "";
    showText(button.dataset.result, `Management evaluated for ${count} position${count === 1 ? "" : "s"}${audit}.`);
    toast(`Management evaluated for ${count} position${count === 1 ? "" : "s"}.`);
  });

  bindGuarded("[data-action=save-pairs]", async (button) => {
    const symbols = [...document.querySelectorAll("[data-pair-checkbox]:checked")].map((item) => item.value);
    const payload = await BeaconApi.request("/api/tenant/commands", { method: "POST", idempotencyKey: "save-pairs", body: { command_type: "SET_PAIRS", symbols } });
    const line = commandReceipt(payload, "Pair selection queued");
    showText(button.dataset.result, line ? `${line} · ${symbols.length} pair${symbols.length === 1 ? "" : "s"} selected` : `Pair selection queued · ${symbols.length} selected.`);
    await refreshReceipts();
    reloadAfterMessage(button.dataset.result);
  });

  bindGuarded("[data-volume-adjust]", async (button) => {
    const symbol = button.dataset.symbol;
    const output = document.querySelector(`[data-volume-value="${symbol}"]`);
    const current = Number(output ? output.textContent : "0");
    const volume_lots = Math.max(.01, current + (button.dataset.volumeAdjust === "up" ? .01 : -.01));
    await BeaconApi.request("/api/tenant/commands", { method: "POST", idempotencyKey: "volume-" + symbol, body: { command_type: "SET_VOLUME", symbol, volume_lots } });
    if (output) output.textContent = volume_lots.toFixed(2);
  });

  bindGuarded("[data-action=save-overlap]", async (button) => {
    const disabled = button.dataset.disabled !== "true";
    const payload = await BeaconApi.request("/api/settings/pro-analysis-overlap", { method: "POST", idempotencyKey: "save-overlap", body: JSON.stringify({ enabled: !disabled }) });
    showText(button.dataset.result, payload && payload.message ? payload.message : "Overlap setting saved.");
    reloadAfterMessage(button.dataset.result);
  });

  // --- Scheduler line (UI-2, step 1: G10 fix) ------------------------------
  // Values come from /api/tenant/runtime, which now derives them from this
  // tenant's own commands. An empty value stays "Never" / "None" only when
  // the server truly has none. A failed read leaves the server line alone.
  window.refreshStatus = async () => {
    // The offline banner covers the state; do not log a fetch error for it.
    if (navigator.onLine === false) return;
    try {
      const payload = await BeaconApi.request("/api/tenant/runtime");
      document.querySelectorAll("[data-last-run]").forEach((node) => {
        const value = payload.last_run || payload.last_cycle || "";
        node.textContent = value ? formatTime(value) + ", " + String(value).replace("T", " ").slice(0, 10) : "Never";
        if (value) node.setAttribute("datetime", value);
      });
      document.querySelectorAll("[data-last-error]").forEach((node) => { node.textContent = payload.last_error || "None"; });
      document.querySelectorAll("[data-next-check]").forEach((node) => { node.textContent = payload.auto_trading_enabled ? "Scheduled" : "Automation stopped"; });
    } catch (error) {
      if (window.BeaconReauth && window.BeaconReauth.onUnauthorized(error)) return;
      // Do not overwrite a correct server-rendered line with an error.
    }
  };

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") { void refreshStatus(); void refreshReceipts(); }
  });

  void refreshStatus();
  void refreshReceipts();
  setInterval(() => { if (document.visibilityState === "visible") void refreshStatus(); }, 30000);
  setInterval(() => { if (document.visibilityState === "visible") void refreshReceipts(); }, 30000);
})();
