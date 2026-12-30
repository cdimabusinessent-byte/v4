(() => {
  "use strict";
  const result = document.querySelector("#ai-result");
  const show = (text, isError = false) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
  };

  const payload = () => ({
    api_key: document.querySelector("#ai-api-key")?.value.trim() || "",
    model_id: document.querySelector("#ai-model-id")?.value.trim() || "",
    api_url: document.querySelector("#ai-api-url")?.value.trim() || "",
    enabled: !!document.querySelector("#ai-enabled")?.checked,
  });

  const call = async (path, options, success) => {
    if (!result) return null;
    show("Working…");
    try {
      const response = await window.BeaconApi.request(path, { ...options, write: true });
      show(success ? success(response) : "Done.");
      return response;
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return null;
      show(error?.message || "Request failed.");
      return null;
    }
  };

  document.querySelector("#ai-save")?.addEventListener("click", async () => {
    const response = await call("/api/me/ai-credentials", { method: "POST", body: payload() }, (data) => `Saved. Configured: ${data.api_key_configured ? "yes" : "no"}.`);
    if (response) {
      const keyInput = document.querySelector("#ai-api-key");
      if (keyInput) keyInput.value = "";
    }
  });

  document.querySelector("#ai-test")?.addEventListener("click", async () => {
    await call("/api/me/ai-credentials/test", { method: "POST", body: {} }, (data) => data.ok ? `Test OK: ${data.response || "ok"}` : `Test failed: ${data.error || "unknown"}`);
  });

  document.querySelector("#ai-refresh")?.addEventListener("click", async () => {
    const headlines = document.querySelector("#ai-headlines")?.value.trim() || "";
    await call("/api/me/ai-credentials/refresh", { method: "POST", body: { headlines } }, (data) => data.error ? `Refresh failed: ${data.error}` : `News bias: ${data.bias} (${(data.tags || []).join(", ")})`);
  });

  // Load current config on page load.
  (async () => {
    try {
      const data = await window.BeaconApi.request("/api/me/ai-credentials", { method: "GET" });
      if (data && data.configured) {
        const model = document.querySelector("#ai-model-id");
        const url = document.querySelector("#ai-api-url");
        const enabled = document.querySelector("#ai-enabled");
        if (model) model.value = data.model_id || "";
        if (url) url.value = data.api_url || "";
        if (enabled) enabled.checked = !!data.enabled;
      } else {
        show("No AI credentials configured. Enter your API key, model, and URL above, then save.");
      }
    } catch (e) {
      // ignore load errors
    }
  })();
})();
