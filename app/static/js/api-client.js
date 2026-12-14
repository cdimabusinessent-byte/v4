(() => {
  const csrfToken = () => sessionStorage.getItem("beacon.csrfToken") || "";
  async function request(url, options = {}) {
    const headers = new Headers(options.headers || {});
    if (!headers.has("Content-Type") && options.body) headers.set("Content-Type", "application/json");
    if (options.method && !["GET", "HEAD", "OPTIONS"].includes(options.method.toUpperCase()) && csrfToken()) headers.set("X-CSRF-Token", csrfToken());
    headers.set("X-Request-Id", crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
    const body = options.body && typeof options.body !== "string" ? JSON.stringify(options.body) : options.body;
    const response = await fetch(url, { ...options, body, headers });
    const type = response.headers.get("content-type") || "";
    const responseBody = type.includes("application/json") ? await response.json() : await response.text();
    if (!response.ok) {
      const detail = typeof responseBody === "object" ? responseBody.detail || JSON.stringify(responseBody) : responseBody;
      const error = new Error(detail || `Request failed (${response.status})`);
      error.status = response.status;
      if (response.status === 401) {
        // The page keeps its route; the user signs in again and reloads.
        window.dispatchEvent(new CustomEvent("beacon:session-expired"));
      }
      throw error;
    }
    return responseBody;
  }
  window.BeaconApi = { request, csrfToken };
})();
