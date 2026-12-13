(() => {
  "use strict";
  const form = document.querySelector("#login-form");
  const result = document.querySelector("#login-result");
  const emailInput = document.querySelector("#email");
  const workspaceField = document.querySelector("#workspace-field");
  const workspaceSelect = document.querySelector("#workspace");
  let workspaces = [];

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
  };

  const renderWorkspaces = (items, currentTenantId) => {
    if (!workspaceField || !workspaceSelect) return;
    workspaces = items || [];
    workspaceSelect.textContent = "";
    for (const item of workspaces) {
      const option = document.createElement("option");
      option.value = item.tenant_id;
      option.textContent = item.is_home ? `${item.name} (home)` : item.name;
      if (item.tenant_id === currentTenantId) option.selected = true;
      workspaceSelect.append(option);
    }
    workspaceField.hidden = workspaces.length < 2;
  };

  const loadWorkspaces = async () => {
    const email = (emailInput?.value || "").trim();
    if (!email) { renderWorkspaces([], ""); return; }
    try {
      const answer = await fetch(`/api/auth/workspaces?email=${encodeURIComponent(email)}`);
      const body = await answer.json();
      if (!answer.ok) { renderWorkspaces([], ""); return; }
      renderWorkspaces(body.items || [], body.home_tenant_id || "");
    } catch (_error) {
      renderWorkspaces([], "");
    }
  };

  emailInput?.addEventListener("change", loadWorkspaces);
  emailInput?.addEventListener("blur", loadWorkspaces);

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    say("Signing in…");
    const chosen = workspaceSelect && !workspaceField.hidden ? workspaceSelect.value : "";
    const payload = {
      email: emailInput.value,
      password: document.querySelector("#password").value,
      device_name: "Beacon Web",
    };
    if (chosen) payload.tenant_id = chosen;
    const response = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const body = await response.json();
    if (!response.ok) { say(body.detail || "Sign in failed.", true); return; }
    // Include the workspaces this sign-in can open, for the picker later.
    sessionStorage.setItem("beacon.csrfToken", body.csrf_token);
    if (body.workspaces) sessionStorage.setItem("beacon.workspaces", JSON.stringify(body.workspaces));
    window.location.assign("/");
  });
})();
