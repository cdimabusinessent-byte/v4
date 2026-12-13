(() => {
  "use strict";
  const form = document.querySelector("#login-form");
  const result = document.querySelector("#login-result");
  const emailInput = document.querySelector("#email");
  const passwordInput = document.querySelector("#password");
  const workspaceField = document.querySelector("#workspace-field");
  const workspaceSelect = document.querySelector("#workspace");
  const submitButton = form?.querySelector("button[type=\"submit\"]");
  const choiceHint = document.querySelector("#workspace-help");
  // State machine: 0 = email+password not yet accepted, 1 = password
  // accepted, now choose the workspace. Workspace names are shown only
  // after the password check passes. A failed check leaks nothing.
  let step = 0;
  let saved = null;

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
  };

  const renderWorkspaces = (items, currentTenantId) => {
    if (!workspaceField || !workspaceSelect) return;
    workspaceSelect.textContent = "";
    for (const item of items) {
      const option = document.createElement("option");
      option.value = item.tenant_id;
      option.textContent = item.is_home ? `${item.name} (home)` : item.name;
      if (item.tenant_id === currentTenantId) option.selected = true;
      workspaceSelect.append(option);
    }
    workspaceField.hidden = items.length < 2;
    if (choiceHint) choiceHint.textContent = items.length >= 2
      ? "Password accepted. Choose a workspace, then continue."
      : "Home opens by default. Choose a team workspace to open it instead.";
  };

  const signIn = async (tenantId) => {
    const payload = {
      email: emailInput.value,
      password: passwordInput.value,
      device_name: "Beacon Web",
    };
    if (tenantId) payload.tenant_id = tenantId;
    const response = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const body = await response.json();
    if (!response.ok) {
      step = 0;
      if (workspaceField) workspaceField.hidden = true;
      say(body.detail || "Sign in failed.", true);
      return null;
    }
    // Include the workspaces this sign-in can open, for the picker later.
    sessionStorage.setItem("beacon.csrfToken", body.csrf_token);
    if (body.workspaces) sessionStorage.setItem("beacon.workspaces", JSON.stringify(body.workspaces));
    return body;
  };

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (step === 0) {
      say("Signing in…");
      const body = await signIn("");
      if (!body) return;
      saved = body;
      const items = body.workspaces || [];
      if (items.length < 2) {
        window.location.assign("/");
        return;
      }
      // Password passed. Only now may names be shown. The session this
      // check created is in home; choosing another workspace switches
      // the session below before we leave this page.
      const home = items.find((item) => item.is_home) || items[0];
      step = 1;
      renderWorkspaces(items, home.tenant_id);
      if (submitButton) submitButton.textContent = "Continue";
      say("Password accepted. Choose your workspace, then continue.");
      return;
    }
    const chosen = workspaceSelect ? workspaceSelect.value : "";
    const home = (saved.workspaces || []).find((item) => item.is_home);
    if (chosen && (!home || chosen !== home.tenant_id)) {
      say("Opening that workspace…");
      // Our session is in home already. A switch call on this session
      // moves it to the chosen workspace and sets a fresh cookie.
      const csrf = sessionStorage.getItem("beacon.csrfToken") || saved.csrf_token || "";
      const switched = await fetch("/api/me/workspaces/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ tenant_id: chosen }),
      });
      const switchedBody = await switched.json();
      if (!switched.ok) { say(switchedBody.detail || "That workspace could not be opened.", true); return; }
      if (switchedBody.csrf_token) sessionStorage.setItem("beacon.csrfToken", switchedBody.csrf_token);
    }
    window.location.assign("/");
  });
})();
