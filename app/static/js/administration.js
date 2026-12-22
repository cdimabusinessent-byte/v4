(() => {
  "use strict";
  const result = document.querySelector("#profile-result");
  const payload = () => ({
    label: document.querySelector("#profile-label").value.trim(),
    login: Number(document.querySelector("#profile-login").value),
    password: document.querySelector("#profile-password").value,
    server: document.querySelector("#profile-server").value.trim(),
    terminal_path: document.querySelector("#profile-terminal")?.value.trim() || null,
    primary_symbol: document.querySelector("#profile-primary-symbol").value.trim(),
    symbols: document.querySelector("#profile-symbols").value.split(",").map((item) => item.trim()).filter(Boolean),
    volume_lots: Number(document.querySelector("#profile-volume").value),
    set_active: false,
  });
  const call = async (path, options, success) => {
    if (!result) return;
    result.textContent = "Working…";
    result.classList.add("is-visible");
    result.classList.remove("is-error");
    try {
      const response = await window.BeaconApi.request(path, { ...options, write: true });
      result.textContent = success(response);
      return response;
    } catch (error) {
      result.classList.add("is-visible", "is-error");
      if (!window.BeaconPlanError || !window.BeaconPlanError.render(result, error)) result.textContent = error.message;
      return null;
    }
  };
  // Show the success line for a few seconds before the reload. An instant
  // reload hides it, so the user never reads what happened.
  const reloadAfterMessage = () => {
    result?.scrollIntoView({ block: "center" });
    window.setTimeout(() => window.location.reload(), 3000);
  };

  document.querySelector("#profile-test")?.addEventListener("click", () => call("/api/mt5/profiles/test", { method: "POST", body: payload() }, (response) => {
    if (Array.isArray(response.symbols) && response.symbols.length) {
      const primary = document.querySelector("#profile-primary-symbol");
      const symbols = document.querySelector("#profile-symbols");
      if (primary) primary.value = response.symbols[0];
      if (symbols) symbols.value = response.symbols.join(", ");
    }
    return response.message || "Connection test completed.";
  }));
  document.querySelector("#profile-save")?.addEventListener("click", async () => {
    const response = await call("/api/mt5/profiles", { method: "POST", body: payload() }, (data) => `Profile ${data.item.label} saved without activation.`);
    if (response) reloadAfterMessage();
  });
  document.querySelectorAll("[data-profile-test]").forEach((button) => button.addEventListener("click", () => call(`/api/mt5/profiles/${button.dataset.profileTest}/test`, { method: "POST", body: {} }, () => "Saved profile connection test completed.")));
  document.querySelectorAll("[data-profile-activate]").forEach((button) => button.addEventListener("click", async () => {
    const approved = await window.BeaconConfirm({ heading: "Activate runtime profile", detail: "This changes the runtime data/execution profile. It does not arm live trading.", phrase: "ACTIVATE" });
    if (!approved) return;
    const response = await call(`/api/mt5/profiles/${button.dataset.profileActivate}/activate`, { method: "POST", body: {} }, () => "Profile active. The isolated account worker will use it. Live trading remains governed separately.");
    if (response) reloadAfterMessage();
  }));
  document.querySelectorAll("[data-signal-save]").forEach((button) => button.addEventListener("click", async () => {
    const id = button.dataset.signalSave;
    const engine = document.querySelector(`[data-signal-engine="${id}"]`)?.value;
    const mode = document.querySelector(`[data-strategy-mode="${id}"]`)?.value;
    if (engine && engine !== "v2") {
      const approved = await window.BeaconConfirm({ heading: "Switch signal engine", detail: "Switching to a non-default engine on an active profile needs confirmation. Backtest it first.", phrase: "SWITCH" });
      if (!approved) return;
    }
    const response = await call(`/api/mt5/profiles/${id}/signal-settings`, { method: "POST", body: { signal_engine_key: engine, strategy_execution_mode: mode, confirmed: true } }, () => "Signal settings saved. They apply on the next worker poll.");
    if (response) reloadAfterMessage();
  }));
  document.querySelectorAll("[data-signal-rollback]").forEach((button) => button.addEventListener("click", async () => {
    const id = button.dataset.signalRollback;
    const response = await call(`/api/mt5/profiles/${id}/signal-settings/rollback`, { method: "POST", body: {} }, () => "Signal settings rolled back. They apply on the next worker poll.");
    if (response) reloadAfterMessage();
  }));
  document.querySelectorAll("[data-profile-delete]").forEach((button) => button.addEventListener("click", async () => {
    const approved = await window.BeaconConfirm({ heading: "Delete inactive profile", detail: "This removes encrypted profile configuration and cannot be undone from this interface.", phrase: "DELETE", danger: true });
    if (!approved) return;
    const response = await call(`/api/mt5/profiles/${button.dataset.profileDelete}`, { method: "DELETE", body: {} }, () => "Profile deleted.");
    if (response) reloadAfterMessage();
  }));

  // --- Favorite symbols (watchlist) ----------------------------------------
  let favorites = new Set();
  const applyFavoriteState = () => {
    document.querySelectorAll("[data-favorite-toggle]").forEach((btn) => {
      const symbol = btn.dataset.favoriteToggle;
      const isFavorite = favorites.has(symbol);
      btn.textContent = isFavorite ? "★" : "☆";
      btn.classList.toggle("is-favorite", isFavorite);
      btn.setAttribute("aria-pressed", String(isFavorite));
    });
    applySymbolFilter();
  };
  const applySymbolFilter = () => {
    const activeBtn = document.querySelector("[data-symbol-filter].is-active");
    const mode = activeBtn ? activeBtn.dataset.symbolFilter : "all";
    let visibleCount = 0;
    document.querySelectorAll("[data-symbol-row]").forEach((row) => {
      const symbol = row.dataset.symbolRow;
      const visible = mode === "all" || favorites.has(symbol);
      row.style.display = visible ? "" : "none";
      if (visible) visibleCount += 1;
    });
    const emptyMessage = document.getElementById("favorites-empty");
    if (emptyMessage) {
      emptyMessage.hidden = !(mode === "favorites" && visibleCount === 0);
    }
  };
  const loadFavorites = async () => {
    try {
      const payload = await window.BeaconApi.request("/api/tenant/favorite-symbols");
      favorites = new Set(payload.symbols || []);
    } catch (error) {
      favorites = new Set();
    }
    applyFavoriteState();
  };
  const saveFavorites = async (set) => {
    try {
      const payload = await window.BeaconApi.request("/api/tenant/favorite-symbols", { method: "POST", body: { symbols: [...set] } });
      favorites = new Set(payload.symbols || []);
    } catch (error) {
      // Keep the in-memory selection if the server is unavailable.
    }
    applyFavoriteState();
  };
  document.querySelectorAll("[data-favorite-toggle]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const symbol = btn.dataset.favoriteToggle;
      if (favorites.has(symbol)) favorites.delete(symbol); else favorites.add(symbol);
      await saveFavorites(favorites);
    });
  });
  document.querySelectorAll("[data-symbol-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-symbol-filter]").forEach((item) => item.classList.remove("is-active"));
      btn.classList.add("is-active");
      applySymbolFilter();
    });
  });
  loadFavorites();
})();
