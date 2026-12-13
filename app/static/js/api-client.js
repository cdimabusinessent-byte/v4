(() => {
  const csrfToken = () => sessionStorage.getItem("beacon.csrfToken") || "";
  let csrfRefresh = null;
  // A new tab has its own (empty) sessionStorage. The cookie is still
  // valid, so fetch a fresh CSRF token for this session instead of
  // letting every write fail with 403.
  const refreshCsrfToken = async () => {
    csrfRefresh = csrfRefresh || fetch("/api/me/csrf").then(async (response) => {
      if (!response.ok) return "";
      const body = await response.json();
      if (body.csrf_token) sessionStorage.setItem("beacon.csrfToken", body.csrf_token);
      return body.csrf_token || "";
    }).catch(() => "").finally(() => { csrfRefresh = null; });
    return csrfRefresh;
  };
  async function request(url, options = {}) {
    const headers = new Headers(options.headers || {});
    if (!headers.has("Content-Type") && options.body) headers.set("Content-Type", "application/json");
    if (options.method && !["GET", "HEAD", "OPTIONS"].includes(options.method.toUpperCase()) && (csrfToken() || (options.credentials !== "omit" && !headers.has("Authorization")))) {
      headers.set("X-CSRF-Token", csrfToken() || (await refreshCsrfToken()));
    }
    headers.set("X-Request-Id", crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
    const body = options.body && typeof options.body !== "string" ? JSON.stringify(options.body) : options.body;
    const response = await fetch(url, { ...options, body, headers });
    const type = response.headers.get("content-type") || "";
    const responseBody = type.includes("application/json") ? await response.json() : await response.text();
    if (!response.ok) {
      const payload = typeof responseBody === "object" && responseBody ? responseBody : null;
      const detail = payload ? payload.detail || payload.message || JSON.stringify(payload) : responseBody;
      const error = new Error(detail || `Request failed (${response.status})`);
      error.status = response.status;
      // Plan refusals carry labels in the body, so the page can explain the
      // refusal instead of printing it as text.
      error.payload = payload;
      throw error;
    }
    return responseBody;
  }
  window.BeaconApi = { request, csrfToken };
})();
