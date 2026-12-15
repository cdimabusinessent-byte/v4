(() => {
  "use strict";
  const form = document.querySelector("#login-form");
  const result = document.querySelector("#login-result");
  const emailInput = document.querySelector("#email");
  const passwordInput = document.querySelector("#password");
  const workspaceField = document.querySelector("#workspace-field");
  const workspaceSelect = document.querySelector("#workspace");
  const submitButton = form?.querySelector("button[type=\"submit\"]");
  // State machine: 0 = email+password not yet accepted, 1 = password
  // accepted, now choose the workspace. Workspace names are shown only
  // after the password check passes. A failed check leaks nothing.
  let step = 0;
  let saved = null;
  let busy = false;

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
  };

  const setBusy = (value) => {
    busy = value;
    if (submitButton) submitButton.disabled = value;
  };

  const resetToStart = () => {
    step = 0;
    saved = null;
    if (workspaceField) workspaceField.hidden = true;
    if (submitButton) submitButton.textContent = "Sign in";
  };

  emailInput?.addEventListener("input", () => { if (step === 1) resetToStart(); });
  passwordInput?.addEventListener("input", () => { if (step === 1) resetToStart(); });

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
  };

  // Step 0 probes the password with workspaces_only: it returns the list
  // but creates no session. Step 1 signs in once, with the chosen
  // workspace, so exactly one session exists.
  const signIn = async (tenantId, probeOnly) => {
    const payload = {
      email: emailInput.value,
      password: passwordInput.value,
      device_name: "Beacon Web",
    };
    if (tenantId) payload.tenant_id = tenantId;
    if (probeOnly) payload.workspaces_only = true;
    let response;
    try {
      response = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    } catch (networkError) {
      resetToStart();
      say("Sign in did not reach the server. Check your connection, then try again.", true);
      return null;
    }
    let body = {};
    try {
      body = await response.json();
    } catch (parseError) {
      body = {};
    }
    if (!response.ok) {
      resetToStart();
      say(body.detail || "Sign in failed.", true);
      return null;
    }
    // Probe answers carry no csrf_token and set no cookie. Only the real
    // sign-in stores the token the signed-in pages need. The workspace
    // list itself is never stored; it dies with this page.
    if (body.csrf_token) sessionStorage.setItem("beacon.csrfToken", body.csrf_token);
    return body;
  };

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    // The form has novalidate: the browser does not block the submit
    // event or show its own bubbles. Check each field here so every
    // failure lands in the result box above the button.
    const checks = [
      [emailInput, "Enter a valid email address."],
      [passwordInput, "Enter your password."],
    ];
    for (const [input, message] of checks) {
      if (input && !input.checkValidity()) {
        say(message, true);
        input.focus();
        return;
      }
    }
    if (step === 0) {
      setBusy(true);
      try {
        say("Signing in…");
        const body = await signIn("", true);
        if (!body) return;
        const items = body.workspaces || [];
        if (items.length < 2) {
          const signedIn = await signIn("", false);
          if (signedIn) window.location.assign("/");
          return;
        }
        // Password passed. Only now may names be shown. No session
        // exists yet; Continue below creates the one real session.
        saved = body;
        const home = items.find((item) => item.is_home) || items[0];
        step = 1;
        renderWorkspaces(items, home.tenant_id);
        if (submitButton) submitButton.textContent = "Continue";
        say("Password accepted. Choose your workspace, then continue.");
      } finally {
        setBusy(false);
      }
      return;
    }
    setBusy(true);
    try {
      const chosen = workspaceSelect ? workspaceSelect.value : "";
      say("Opening that workspace…");
      const body = await signIn(chosen, false);
      if (!body) return;
      const next = new URLSearchParams(window.location.search).get("next") || "";
      // Stay on this origin and never replay a mutation; only open a safe path.
      window.location.assign(next.startsWith("/") && !next.startsWith("//") ? next : "/");
    } finally {
      setBusy(false);
    }
  });

  // Safety net: a click that never becomes a submit must not stay silent.
  // The form uses novalidate, so a normal click always fires submit. If
  // this fires and the result box is still empty after a tick, the submit
  // handler did not run. Say so, then try the submit once more.
  submitButton?.addEventListener("click", () => {
    window.setTimeout(() => {
      if (!result || result.textContent.trim() || busy) return;
      say("Sign in did not start. ", true);
      form?.requestSubmit ? form.requestSubmit(submitButton) : form?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    }, 0);
  });
})();
