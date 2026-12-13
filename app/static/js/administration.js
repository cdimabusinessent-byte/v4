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
    try {
      const response = await window.BeaconApi.request(path, { ...options, write: true });
      result.textContent = success(response);
      return response;
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return null;
      result.classList.remove("is-plan-error");
      result.textContent = error.message;
      return null;
    }
  };

  document.querySelector("#profile-test")?.addEventListener("click", () => call("/api/mt5/profiles/test", { method: "POST", body: payload() }, (response) => response.message || "Connection test completed."));
  document.querySelector("#profile-save")?.addEventListener("click", async () => {
    const response = await call("/api/mt5/profiles", { method: "POST", body: payload() }, (data) => `Profile ${data.item.label} saved without activation.`);
    if (response) window.setTimeout(() => window.location.reload(), 500);
  });
  document.querySelectorAll("[data-profile-test]").forEach((button) => button.addEventListener("click", () => call(`/api/mt5/profiles/${button.dataset.profileTest}/test`, { method: "POST", body: {} }, () => "Saved profile connection test completed.")));
  document.querySelectorAll("[data-profile-activate]").forEach((button) => button.addEventListener("click", async () => {
    const approved = await window.BeaconDialogs.confirm({ title: "Activate runtime profile", message: "This changes the runtime data/execution profile. It does not arm live trading.", expected: "ACTIVATE" });
    if (!approved) return;
    const response = await call(`/api/mt5/profiles/${button.dataset.profileActivate}/activate`, { method: "POST", body: {} }, () => "Profile queued for its isolated account worker. Live trading remains governed separately.");
    if (response) window.location.reload();
  }));
  document.querySelectorAll("[data-profile-delete]").forEach((button) => button.addEventListener("click", async () => {
    const approved = await window.BeaconDialogs.confirm({ title: "Delete inactive profile", message: "This removes encrypted profile configuration and cannot be undone from this interface.", expected: "DELETE" });
    if (!approved) return;
    const response = await call(`/api/mt5/profiles/${button.dataset.profileDelete}`, { method: "DELETE", body: {} }, () => "Profile deleted.");
    if (response) window.location.reload();
  }));
})();
