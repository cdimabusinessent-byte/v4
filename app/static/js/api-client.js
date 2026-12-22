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

  // Idempotency (UI-2): one key per user intent, kept until the request
  // succeeds. A retry after a timeout or a double click reuses the same
  // key, so the server can answer with the first result instead of making
  // a second command. The key is stored per action name in memory only.
  const pendingKeys = new Map();
  const newId = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + "-" + Math.random().toString(16).slice(2));
  const keyFor = (name) => {
    if (!name) return newId();
    if (!pendingKeys.has(name)) pendingKeys.set(name, newId());
    return pendingKeys.get(name);
  };
  const doneKey = (name) => { if (name) pendingKeys.delete(name); };

  async function request(url, options = {}) {
    const headers = new Headers(options.headers || {});
    if (!headers.has("Content-Type") && options.body) headers.set("Content-Type", "application/json");
    const method = (options.method || "GET").toUpperCase();
    const isWrite = !["GET", "HEAD", "OPTIONS"].includes(method);
    if (isWrite && (csrfToken() || (options.credentials !== "omit" && !headers.has("Authorization")))) {
      headers.set("X-CSRF-Token", csrfToken() || (await refreshCsrfToken()));
    }
    if (isWrite && !headers.has("X-Idempotency-Key")) {
      headers.set("X-Idempotency-Key", keyFor(options.idempotencyKey || url + ":" + method));
    }
    headers.set("X-Request-Id", crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
    const body = options.body && typeof options.body !== "string" ? JSON.stringify(options.body) : options.body;
    let response;
    try {
      response = await fetch(url, { ...options, body, headers });
    } catch (networkError) {
      // Keep the key: the caller may retry this exact intent safely.
      throw networkError;
    }
    const type = response.headers.get("content-type") || "";
    const responseBody = type.includes("application/json") ? await response.json() : await response.text();
    if (!response.ok) {
      const payload = typeof responseBody === "object" && responseBody ? responseBody : null;
      const rawDetail = payload ? payload.detail || payload.message || "The request failed." : responseBody;
      const detail = Array.isArray(rawDetail)
        ? rawDetail.map((item) => (typeof item === "string" ? item : item?.msg || JSON.stringify(item))).join("; ")
        : rawDetail;
      const error = new Error(detail || `Request failed (${response.status})`);
      error.status = response.status;
      error.requestId = response.headers.get("x-request-id") || "";
      // Plan refusals carry labels in the body, so the page can explain the
      // refusal instead of printing it as text.
      error.payload = payload;
      if (response.status === 401) {
        // The page keeps its route; the user signs in again and reloads.
        window.dispatchEvent(new CustomEvent("beacon:session-expired"));
      }
      throw error;
    }
    // Success clears the intent. A new click on the same control gets a
    // fresh key and is a new intent.
    doneKey(options.idempotencyKey || url + ":" + method);
    return responseBody;
  }
  window.BeaconApi = { request, csrfToken };
})();
