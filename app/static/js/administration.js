(() => {
  "use strict";
  const result = document.querySelector("#profile-result");
  const profileField = (selector) => document.querySelector(selector);
  const formValues = () => {
    const values = {
      label: profileField("#profile-label").value.trim(),
      login: Number(profileField("#profile-login").value),
      server: profileField("#profile-server").value.trim(),
      terminal_path: profileField("#profile-terminal")?.value.trim() || null,
      worker_host_id: profileField("#profile-worker-host")?.value.trim() || null,
      primary_symbol: profileField("#profile-primary-symbol").value.trim(),
      symbols: profileField("#profile-symbols").value.split(",").map((item) => item.trim()).filter(Boolean),
      volume_lots: Number(profileField("#profile-volume").value),
    };
    const password = profileField("#profile-password").value;
    if (password) values.password = password;
    return values;
  };
  const payload = () => ({ ...formValues(), set_active: false });
  let editingProfileId = null;
  const formWrap = document.querySelector("#profile-form-wrap");
  const lockedNote = document.querySelector("#profile-intake-locked");
  const saveButton = document.querySelector("#profile-save");
  const testButton = document.querySelector("#profile-test");
  const cancelEditButton = document.querySelector("#profile-cancel-edit");
  const setInput = (selector, value) => {
    const input = profileField(selector);
    if (input) input.value = value == null ? "" : String(value);
  };
  const leaveEditMode = () => {
    editingProfileId = null;
    const locked = formWrap?.dataset.profilesLocked === "true";
    if (formWrap) formWrap.hidden = locked;
    if (lockedNote) lockedNote.hidden = false;
    const password = profileField("#profile-password");
    if (password) {
      password.required = true;
      password.placeholder = "";
      password.value = "";
    }
    if (saveButton) saveButton.textContent = "Save profile";
    if (testButton) {
      testButton.disabled = false;
      testButton.title = "";
    }
    if (cancelEditButton) cancelEditButton.hidden = true;
  };
  const enterEditMode = (profile) => {
    editingProfileId = profile.id;
    if (formWrap) formWrap.hidden = false;
    if (lockedNote) lockedNote.hidden = true;
    setInput("#profile-label", profile.label);
    setInput("#profile-login", profile.login);
    setInput("#profile-password", "");
    setInput("#profile-server", profile.server);
    setInput("#profile-terminal", profile.terminal_path || "");
    setInput("#profile-worker-host", profile.worker_host_id || "");
    setInput("#profile-primary-symbol", profile.primary_symbol || "");
    setInput("#profile-symbols", (profile.symbols || []).join(","));
    setInput("#profile-volume", profile.volume_lots);
    const password = profileField("#profile-password");
    if (password) {
      password.required = false;
      password.placeholder = "Leave blank to keep the saved password";
    }
    if (saveButton) saveButton.textContent = "Save changes";
    if (testButton) {
      testButton.disabled = true;
      testButton.title = "Save changes, then use Test on the saved profile.";
    }
    if (cancelEditButton) cancelEditButton.hidden = false;
    formWrap?.scrollIntoView({ block: "center" });
  };
  const formatAccount = (response) => {
    if (!response || response.ok === false) {
      return `Connection failed: ${response?.error || "unknown error"}`;
    }
    const a = response.account || {};
    const parts = [];
    if (a.login != null) parts.push(`Login ${a.login}`);
    if (a.server) parts.push(`on ${a.server}`);
    if (a.balance != null) parts.push(`Balance ${Number(a.balance).toFixed(2)}`);
    if (a.equity != null) parts.push(`Equity ${Number(a.equity).toFixed(2)}`);
    if (a.trade_mode_label || a.trade_mode != null) parts.push(`Trade mode ${a.trade_mode_label || a.trade_mode}`);
    if (response.active_positions != null) parts.push(`Active positions ${response.active_positions}`);
    if (Array.isArray(response.symbols) && response.symbols.length) parts.push(`${response.symbols.length} symbols`);
    if (response.algo_trading_enabled === true) parts.push("Algo trading On");
    else if (response.algo_trading_enabled === false) parts.push("Algo trading Off — turn on AutoTrading in MT5");
    else parts.push("Algo trading Unknown");
    return (response.ok === false ? "Connection failed" : "Connection OK") + (parts.length ? " — " + parts.join(", ") : "");
  };
  const call = async (path, options, success) => {
    if (!result) return;
    result.textContent = "Working…";
    result.classList.add("is-visible");
    result.classList.remove("is-error");
    try {
      const response = await window.BeaconApi.request(path, { ...options, write: true });
      const message = typeof success === "function" ? success(response) : success;
      result.textContent = message || formatAccount(response);
      if (response && response.ok === false) result.classList.add("is-error");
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
    return formatAccount(response);
  }));
  document.querySelector("#profile-save")?.addEventListener("click", async () => {
    if (editingProfileId != null) {
      const response = await call(`/api/mt5/profiles/${editingProfileId}`, { method: "PATCH", body: formValues() }, (data) => `Profile ${data.item.label} updated. Test it again to refresh the connection status.`);
      if (response) reloadAfterMessage();
      return;
    }
    const response = await call("/api/mt5/profiles", { method: "POST", body: payload() }, (data) => `Profile ${data.item.label} saved without activation.`);
    if (response) reloadAfterMessage();
  });
  document.querySelector("#profile-cancel-edit")?.addEventListener("click", leaveEditMode);
  document.querySelectorAll("[data-profile-edit]").forEach((button) => button.addEventListener("click", async () => {
    try {
      const data = await window.BeaconApi.request("/api/mt5/profiles");
      const profile = (data.items || []).find((item) => String(item.id) === String(button.dataset.profileEdit));
      if (!profile) {
        if (result) {
          result.textContent = "Profile not found.";
          result.classList.add("is-visible", "is-error");
        }
        return;
      }
      enterEditMode(profile);
    } catch (error) {
      if (result) {
        result.textContent = error.message;
        result.classList.add("is-visible", "is-error");
      }
    }
  }));
  document.querySelectorAll("[data-profile-test]").forEach((button) => button.addEventListener("click", () => call(`/api/mt5/profiles/${button.dataset.profileTest}/test`, { method: "POST", body: {} }, (response) => formatAccount(response))));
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
    const singleStrategy = document.querySelector(`[data-single-strategy="${id}"]`)?.value;
    if (engine && engine !== "v2") {
      const approved = await window.BeaconConfirm({ heading: "Switch signal engine", detail: "Switching to a non-default engine on an active profile needs confirmation. Backtest it first.", phrase: "SWITCH" });
      if (!approved) return;
    }
    const response = await call(`/api/mt5/profiles/${id}/signal-settings`, { method: "POST", body: { signal_engine_key: engine, strategy_execution_mode: mode, single_strategy_name: singleStrategy, confirmed: true } }, () => "Signal settings saved. They apply on the next worker poll.");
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

  // Administration tabs
  const adminTabs = [...document.querySelectorAll("[data-admin-tab]")];
  const adminPanels = document.querySelectorAll("[data-admin-panel]");
  if (adminTabs.length) {
    const showPanel = (name, focus = false) => {
      adminPanels.forEach((p) => { p.hidden = p.getAttribute("data-admin-panel") !== name; });
      adminTabs.forEach((t) => {
        const active = t.getAttribute("data-admin-tab") === name;
        t.classList.toggle("is-active", active);
        t.setAttribute("aria-selected", active ? "true" : "false");
        t.setAttribute("tabindex", active ? "0" : "-1");
        if (active && focus) t.focus();
      });
    };
    adminTabs.forEach((t, index) => {
      t.addEventListener("click", () => showPanel(t.getAttribute("data-admin-tab")));
      t.addEventListener("keydown", (event) => {
        let next = null;
        if (event.key === "ArrowRight") next = adminTabs[(index + 1) % adminTabs.length];
        else if (event.key === "ArrowLeft") next = adminTabs[(index - 1 + adminTabs.length) % adminTabs.length];
        else if (event.key === "Home") next = adminTabs[0];
        else if (event.key === "End") next = adminTabs[adminTabs.length - 1];
        if (!next) return;
        event.preventDefault();
        showPanel(next.getAttribute("data-admin-tab"), true);
      });
    });
    showPanel(adminTabs[0].getAttribute("data-admin-tab"));
  }

  // --- Intelligence source controls (platform administrators) ------------
  const sourceResult = document.querySelector("#intelligence-source-result");
  const showSourceResult = (message, failed = false) => {
    if (!sourceResult) return;
    sourceResult.textContent = message;
    sourceResult.classList.add("is-visible");
    sourceResult.classList.toggle("is-error", failed);
  };
  const reloadAfterSourceMessage = () => {
    sourceResult?.scrollIntoView({ block: "center" });
    window.setTimeout(() => window.location.replace(window.location.href), 2000);
  };
  document.querySelector("[data-intelligence-refresh]")?.addEventListener("click", async () => {
    showSourceResult("Running refresh pass…");
    try {
      const response = await window.BeaconApi.request("/api/intelligence/refresh", { method: "POST", body: {}, write: true });
      const refresh = response?.refresh || {};
      if (refresh.skipped || refresh.enabled === false) {
        const message = refresh.reason === "intelligence_disabled"
          ? "Refresh skipped. The intelligence engine is off. No sources ran."
          : "Refresh skipped. No sources ran.";
        showSourceResult(message);
        return;
      }
      showSourceResult(`Refresh complete. Due ${refresh.due ?? 0}, stored ${refresh.stored ?? 0}, failed ${refresh.failed ?? 0}.`);
      reloadAfterSourceMessage();
    } catch (error) {
      showSourceResult(error.message || "The refresh pass failed.", true);
    }
  });
  document.querySelectorAll("[data-intelligence-source]").forEach((button) => {
    button.addEventListener("click", async () => {
      const code = button.dataset.intelligenceSource;
      const currentlyEnabled = button.dataset.sourceEnabled === "true";
      const nextEnabled = !currentlyEnabled;
      if (nextEnabled) {
        const approved = window.BeaconConfirm
          ? await window.BeaconConfirm({ heading: "Enable source", detail: "Confirm that you reviewed the source terms and licence for metadata use.", phrase: "ENABLE" })
          : window.confirm("Confirm that you reviewed the source terms and licence for metadata use.");
        if (!approved) return;
      }
      showSourceResult("Saving source…");
      try {
        const payload = nextEnabled
          ? { enabled: true, terms_reviewed_at: new Date().toISOString(), terms_note: "Terms reviewed in platform administration." }
          : { enabled: false };
        await window.BeaconApi.request(`/api/intelligence/sources/${encodeURIComponent(code)}`, { method: "PATCH", body: payload, write: true });
        showSourceResult(`${code} ${nextEnabled ? "enabled" : "disabled"}.`);
        reloadAfterSourceMessage();
      } catch (error) {
        showSourceResult(error.message || "The source could not be updated.", true);
      }
    });
  });

  // --- FVG sell setup condition (per tenant) ------------------------------
  const fvgConditionBox = document.querySelector("#fvg-sell-setup-enabled");
  const fvgConditionSave = document.querySelector("#fvg-sell-setup-save");
  const fvgConditionResult = document.querySelector("#fvg-sell-setup-result");
  const showFvgConditionResult = (message, failed = false) => {
    if (!fvgConditionResult) return;
    fvgConditionResult.textContent = message;
    fvgConditionResult.classList.add("is-visible");
    fvgConditionResult.classList.toggle("is-error", failed);
  };
  if (fvgConditionBox && fvgConditionSave) {
    window.BeaconApi.request("/api/fvg-sell-setup/settings")
      .then((answer) => { fvgConditionBox.checked = Boolean(answer && answer.enabled); })
      .catch(() => { showFvgConditionResult("Could not load the FVG sell setup condition.", true); });
    fvgConditionSave.addEventListener("click", async () => {
      fvgConditionSave.disabled = true;
      try {
        const answer = await window.BeaconApi.request("/api/fvg-sell-setup/settings", {
          method: "POST",
          body: { enabled: fvgConditionBox.checked },
          write: true,
        });
        fvgConditionBox.checked = Boolean(answer && answer.enabled);
        showFvgConditionResult(answer && answer.enabled ? "FVG sell setup enabled for this tenant." : "FVG sell setup disabled for this tenant.");
      } catch (error) {
        showFvgConditionResult(error.message || "Could not save the FVG sell setup condition.", true);
      } finally {
        fvgConditionSave.disabled = false;
      }
    });
  }

  // Auto-load account details for the active profile on page open.
  const statusResult = document.querySelector("#account-status-result");
  const activeBtn = document.querySelector("[data-profile-active='true']");
  if (statusResult && activeBtn) {
    (async () => {
      statusResult.innerHTML = '<span class="skeleton skeleton--text" aria-hidden="true"></span>';
      try {
        const response = await window.BeaconApi.request(`/api/mt5/profiles/${activeBtn.dataset.profileTest}/test`, { method: "POST", body: {} });
        statusResult.textContent = formatAccount(response);
        if (response && response.ok === false) statusResult.classList.add("is-error");
      } catch (error) {
        statusResult.classList.add("is-error");
        statusResult.textContent = error.message;
      }
    })();
  }

  // Per-profile risk overrides (advanced plans).
  const riskResult = document.querySelector('#risk-override-result');
  const riskProfileSelect = document.querySelector('#risk-override-profile');
  const riskForm = document.querySelector('#risk-override-form');
  const riskFieldMap = {
    'ro-daily-loss': 'risk_daily_loss_limit_pct',
    'ro-kill-switch': 'risk_daily_loss_kill_switch_pct',
    'ro-weekly-loss': 'risk_weekly_loss_limit_pct',
    'ro-drawdown': 'risk_total_drawdown_limit_pct',
    'ro-consecutive': 'risk_max_consecutive_losses',
    'ro-per-trade': 'risk_mt5_per_trade_pct',
    'ro-max-positions': 'risk_mt5_max_active_positions',
    'ro-min-seconds': 'risk_min_seconds_between_trades',
    'ro-spread-pct': 'risk_max_spread_pct',
    'ro-slippage': 'risk_max_slippage_pct',
  };
  let loadedRiskOverrides = {};
  let loadedRiskSymbolVolumes = null;
  let loadedRiskAutoTrading = null;
  let loadedRiskSessionFilter = null;
  const loadRiskOverride = async (profileId) => {
    if (!profileId) { if (riskForm) riskForm.hidden = true; return; }
    if (riskForm) riskForm.hidden = false;
    Object.keys(riskFieldMap).forEach((id) => {
      const input = document.querySelector('#' + id);
      if (input) input.value = '';
    });
    loadedRiskOverrides = {};
    try {
      const data = await window.BeaconApi.request(`/api/risk-overrides/${profileId}`);
      const override = data && data.override;
      if (override) {
        Object.entries(riskFieldMap).forEach(([inputId, field]) => {
          const input = document.querySelector('#' + inputId);
          if (input && override[field] != null) input.value = override[field];
          loadedRiskOverrides[field] = override[field] == null ? null : override[field];
        });
        const svInput = document.querySelector('#ro-symbol-volumes');
        if (svInput) svInput.value = override.symbol_volume_json ? (typeof override.symbol_volume_json === 'string' ? override.symbol_volume_json : JSON.stringify(override.symbol_volume_json)) : '';
        loadedRiskSymbolVolumes = override.symbol_volume_json == null ? null : override.symbol_volume_json;
        const roAtSelect = document.querySelector('#ro-auto-trading');
        if (roAtSelect) roAtSelect.value = override.auto_trading_enabled == null ? '' : String(override.auto_trading_enabled);
        loadedRiskAutoTrading = override.auto_trading_enabled == null ? null : override.auto_trading_enabled;
        const roSfInput = document.querySelector('#ro-session-filter');
        if (roSfInput) roSfInput.value = override.session_filter_json ? (typeof override.session_filter_json === 'string' ? override.session_filter_json : JSON.stringify(override.session_filter_json)) : '';
        loadedRiskSessionFilter = override.session_filter_json == null ? null : override.session_filter_json;
      } else {
        Object.values(riskFieldMap).forEach((field) => { loadedRiskOverrides[field] = null; });
        const svInput = document.querySelector('#ro-symbol-volumes');
        if (svInput) svInput.value = '';
        loadedRiskSymbolVolumes = null;
        const roAtSelect = document.querySelector('#ro-auto-trading');
        if (roAtSelect) roAtSelect.value = '';
        loadedRiskAutoTrading = null;
        const roSfInput = document.querySelector('#ro-session-filter');
        if (roSfInput) roSfInput.value = '';
        loadedRiskSessionFilter = null;
      }
    } catch (error) {
      if (riskResult) {
        riskResult.classList.add('is-visible', 'is-error');
        if (!window.BeaconPlanError || !window.BeaconPlanError.render(riskResult, error)) riskResult.textContent = error.message;
      }
    }
  };
  riskProfileSelect?.addEventListener('change', () => loadRiskOverride(riskProfileSelect.value));
  document.querySelector('#risk-override-save')?.addEventListener('click', async () => {
    const profileId = riskProfileSelect?.value;
    if (!profileId) return;
    const overrides = {};
    Object.entries(riskFieldMap).forEach(([inputId, field]) => {
      const input = document.querySelector('#' + inputId);
      const value = input ? input.value.trim() : '';
      const loaded = loadedRiskOverrides[field];
      if (value === '') {
        if (loaded != null) overrides[field] = null;
      } else {
        overrides[field] = Number(value);
      }
    });
    const svInput = document.querySelector('#ro-symbol-volumes');
    const svValue = svInput ? svInput.value.trim() : '';
    if (svValue === '') {
      if (loadedRiskSymbolVolumes != null) overrides.symbol_volume_json = null;
    } else {
      overrides.symbol_volume_json = svValue;
    }
    const roAtSelect = document.querySelector('#ro-auto-trading');
    const roAtValue = roAtSelect ? roAtSelect.value.trim() : '';
    if (roAtValue === '') {
      if (loadedRiskAutoTrading != null) overrides.auto_trading_enabled = null;
    } else {
      overrides.auto_trading_enabled = roAtValue === 'true';
    }
    const roSfInput = document.querySelector('#ro-session-filter');
    const roSfValue = roSfInput ? roSfInput.value.trim() : '';
    if (roSfValue === '') {
      if (loadedRiskSessionFilter != null) overrides.session_filter_json = null;
    } else {
      overrides.session_filter_json = roSfValue;
    }
    if (Object.keys(overrides).length === 0) {
      if (riskResult) {
        riskResult.classList.add('is-visible');
        riskResult.textContent = 'No changes to save.';
      }
      return;
    }
    try {
      await window.BeaconApi.request(`/api/risk-overrides/${profileId}`, { method: 'PUT', body: { overrides, updated_by: 'administration' }, write: true });
      if (riskResult) {
        riskResult.classList.remove('is-error');
        riskResult.classList.add('is-visible');
        riskResult.textContent = 'Risk overrides saved. They apply on the next worker poll.';
      }
    } catch (error) {
      if (riskResult) {
        riskResult.classList.add('is-visible', 'is-error');
        if (!window.BeaconPlanError || !window.BeaconPlanError.render(riskResult, error)) riskResult.textContent = error.message;
      }
    }
  });
  document.querySelector('#risk-override-reset')?.addEventListener('click', async () => {
    const profileId = riskProfileSelect?.value;
    if (!profileId) return;
    try {
      await window.BeaconApi.request(`/api/risk-overrides/${profileId}`, { method: 'DELETE', write: true });
      Object.keys(riskFieldMap).forEach((id) => {
        const input = document.querySelector('#' + id);
        if (input) input.value = '';
      });
      const riskSvInput = document.querySelector('#ro-symbol-volumes');
      if (riskSvInput) riskSvInput.value = '';
      loadedRiskOverrides = {};
      Object.values(riskFieldMap).forEach((field) => { loadedRiskOverrides[field] = null; });
      loadedRiskSymbolVolumes = null;
      const riskAtSelect = document.querySelector('#ro-auto-trading');
      if (riskAtSelect) riskAtSelect.value = '';
      loadedRiskAutoTrading = null;
      const riskSfInput = document.querySelector('#ro-session-filter');
      if (riskSfInput) riskSfInput.value = '';
      loadedRiskSessionFilter = null;
      if (riskResult) {
        riskResult.classList.remove('is-error');
        riskResult.classList.add('is-visible');
        riskResult.textContent = 'Risk overrides reset to platform defaults.';
      }
    } catch (error) {
      if (riskResult) {
        riskResult.classList.add('is-visible', 'is-error');
        if (!window.BeaconPlanError || !window.BeaconPlanError.render(riskResult, error)) riskResult.textContent = error.message;
      }
    }
  });
  if (riskProfileSelect && riskProfileSelect.value) loadRiskOverride(riskProfileSelect.value);

  // Tenant-level risk defaults (advanced plans).
  const tenantDefaultsResult = document.querySelector('#tenant-risk-defaults-result');
  const tenantDefaultsFieldMap = {
    'td-daily-loss': 'risk_daily_loss_limit_pct',
    'td-kill-switch': 'risk_daily_loss_kill_switch_pct',
    'td-weekly-loss': 'risk_weekly_loss_limit_pct',
    'td-drawdown': 'risk_total_drawdown_limit_pct',
    'td-consecutive': 'risk_max_consecutive_losses',
    'td-per-trade': 'risk_mt5_per_trade_pct',
    'td-max-positions': 'risk_mt5_max_active_positions',
    'td-min-seconds': 'risk_min_seconds_between_trades',
    'td-spread-pct': 'risk_max_spread_pct',
    'td-slippage': 'risk_max_slippage_pct',
  };
  let loadedTenantDefaults = {};
  let loadedTenantSymbolVolumes = null;
  let loadedTenantAutoTrading = null;
  let loadedTenantSessionFilter = null;
  const loadTenantRiskDefaults = async () => {
    const form = document.querySelector('#tenant-risk-defaults-form');
    if (!form) return;
    Object.keys(tenantDefaultsFieldMap).forEach((id) => {
      const input = document.querySelector('#' + id);
      if (input) input.value = '';
    });
    loadedTenantDefaults = {};
    try {
      const data = await window.BeaconApi.request('/api/tenant-risk-defaults');
      const override = data && data.override;
      if (override) {
        Object.entries(tenantDefaultsFieldMap).forEach(([inputId, field]) => {
          const input = document.querySelector('#' + inputId);
          if (input && override[field] != null) input.value = override[field];
          loadedTenantDefaults[field] = override[field] == null ? null : override[field];
        });
        const svInput = document.querySelector('#td-symbol-volumes');
        if (svInput) svInput.value = override.symbol_volume_json ? (typeof override.symbol_volume_json === 'string' ? override.symbol_volume_json : JSON.stringify(override.symbol_volume_json)) : '';
        loadedTenantSymbolVolumes = override.symbol_volume_json == null ? null : override.symbol_volume_json;
        const atSelect = document.querySelector('#td-auto-trading');
        if (atSelect) atSelect.value = override.auto_trading_enabled == null ? '' : String(override.auto_trading_enabled);
        loadedTenantAutoTrading = override.auto_trading_enabled == null ? null : override.auto_trading_enabled;
        const sfInput = document.querySelector('#td-session-filter');
        if (sfInput) sfInput.value = override.session_filter_json ? (typeof override.session_filter_json === 'string' ? override.session_filter_json : JSON.stringify(override.session_filter_json)) : '';
        loadedTenantSessionFilter = override.session_filter_json == null ? null : override.session_filter_json;
      } else {
        Object.values(tenantDefaultsFieldMap).forEach((field) => { loadedTenantDefaults[field] = null; });
        const svInput = document.querySelector('#td-symbol-volumes');
        if (svInput) svInput.value = '';
        loadedTenantSymbolVolumes = null;
        const atSelect = document.querySelector('#td-auto-trading');
        if (atSelect) atSelect.value = '';
        loadedTenantAutoTrading = null;
        const sfInput = document.querySelector('#td-session-filter');
        if (sfInput) sfInput.value = '';
        loadedTenantSessionFilter = null;
      }
    } catch (error) {
      if (tenantDefaultsResult) {
        tenantDefaultsResult.classList.add('is-visible', 'is-error');
        if (!window.BeaconPlanError || !window.BeaconPlanError.render(tenantDefaultsResult, error)) tenantDefaultsResult.textContent = error.message;
      }
    }
  };
  document.querySelector('#tenant-risk-defaults-save')?.addEventListener('click', async () => {
    const overrides = {};
    Object.entries(tenantDefaultsFieldMap).forEach(([inputId, field]) => {
      const input = document.querySelector('#' + inputId);
      const value = input ? input.value.trim() : '';
      const loaded = loadedTenantDefaults[field];
      if (value === '') {
        if (loaded != null) overrides[field] = null;
      } else {
        overrides[field] = Number(value);
      }
    });
    const tdSvInput = document.querySelector('#td-symbol-volumes');
    const tdSvValue = tdSvInput ? tdSvInput.value.trim() : '';
    if (tdSvValue === '') {
      if (loadedTenantSymbolVolumes != null) overrides.symbol_volume_json = null;
    } else {
      overrides.symbol_volume_json = tdSvValue;
    }
    const tdAtSelect = document.querySelector('#td-auto-trading');
    const tdAtValue = tdAtSelect ? tdAtSelect.value.trim() : '';
    if (tdAtValue === '') {
      if (loadedTenantAutoTrading != null) overrides.auto_trading_enabled = null;
    } else {
      overrides.auto_trading_enabled = tdAtValue === 'true';
    }
    const tdSfInput = document.querySelector('#td-session-filter');
    const tdSfValue = tdSfInput ? tdSfInput.value.trim() : '';
    if (tdSfValue === '') {
      if (loadedTenantSessionFilter != null) overrides.session_filter_json = null;
    } else {
      overrides.session_filter_json = tdSfValue;
    }
    if (Object.keys(overrides).length === 0) {
      if (tenantDefaultsResult) {
        tenantDefaultsResult.classList.add('is-visible');
        tenantDefaultsResult.textContent = 'No changes to save.';
      }
      return;
    }
    try {
      await window.BeaconApi.request('/api/tenant-risk-defaults', { method: 'PUT', body: { overrides, updated_by: 'administration' }, write: true });
      if (tenantDefaultsResult) {
        tenantDefaultsResult.classList.remove('is-error');
        tenantDefaultsResult.classList.add('is-visible');
        tenantDefaultsResult.textContent = 'Tenant risk defaults saved. They apply on the next worker poll.';
      }
      await loadTenantRiskDefaults();
    } catch (error) {
      if (tenantDefaultsResult) {
        tenantDefaultsResult.classList.add('is-visible', 'is-error');
        if (!window.BeaconPlanError || !window.BeaconPlanError.render(tenantDefaultsResult, error)) tenantDefaultsResult.textContent = error.message;
      }
    }
  });
  document.querySelector('#tenant-risk-defaults-reset')?.addEventListener('click', async () => {
    try {
      await window.BeaconApi.request('/api/tenant-risk-defaults', { method: 'DELETE', write: true });
      Object.keys(tenantDefaultsFieldMap).forEach((id) => {
        const input = document.querySelector('#' + id);
        if (input) input.value = '';
      });
      const tdSvInput = document.querySelector('#td-symbol-volumes');
      if (tdSvInput) tdSvInput.value = '';
      loadedTenantDefaults = {};
      Object.values(tenantDefaultsFieldMap).forEach((field) => { loadedTenantDefaults[field] = null; });
      loadedTenantSymbolVolumes = null;
      const tdAtSelect = document.querySelector('#td-auto-trading');
      if (tdAtSelect) tdAtSelect.value = '';
      loadedTenantAutoTrading = null;
      const tdSfInput = document.querySelector('#td-session-filter');
      if (tdSfInput) tdSfInput.value = '';
      loadedTenantSessionFilter = null;
      if (tenantDefaultsResult) {
        tenantDefaultsResult.classList.remove('is-error');
        tenantDefaultsResult.classList.add('is-visible');
        tenantDefaultsResult.textContent = 'Tenant risk defaults reset to platform defaults.';
      }
    } catch (error) {
      if (tenantDefaultsResult) {
        tenantDefaultsResult.classList.add('is-visible', 'is-error');
        if (!window.BeaconPlanError || !window.BeaconPlanError.render(tenantDefaultsResult, error)) tenantDefaultsResult.textContent = error.message;
      }
    }
  });
  loadTenantRiskDefaults();

})();
