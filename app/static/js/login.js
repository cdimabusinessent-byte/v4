(() => {
  "use strict";
  const form = document.querySelector("#login-form");
  const result = document.querySelector("#login-result");
  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    result.textContent = "Signing in…";
    const response = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: document.querySelector("#email").value, password: document.querySelector("#password").value, device_name: "Beacon Web" }) });
    const body = await response.json();
    if (!response.ok) { result.textContent = body.detail || "Sign in failed."; return; }
    sessionStorage.setItem("beacon.csrfToken", body.csrf_token);
    const next = new URLSearchParams(window.location.search).get("next") || "";
    // Stay on this origin and never replay a mutation; only open a safe path.
    window.location.assign(next.startsWith("/") && !next.startsWith("//") ? next : "/");
  });
})();
