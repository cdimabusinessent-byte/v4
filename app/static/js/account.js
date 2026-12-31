(() => {
  const show = (id, text, isError) => {
    const node = document.querySelector(id);
    if (!node) return;
    node.textContent = text;
    node.classList.add("is-visible");
    node.classList.toggle("is-error", Boolean(isError));
    node.scrollIntoView({ block: "center", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  };
  const reloadLater = () => window.setTimeout(() => window.location.reload(), 3000);

  document.querySelector("#api-key-create")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const label = document.querySelector("#api-key-label")?.value || "My key";
      const scopes = Array.from(document.querySelectorAll("input[data-api-key-scope]:checked")).map((node) => node.value);
      const payload = await window.BeaconApi.request("/api/me/api-keys", {
        method: "POST",
        body: JSON.stringify({ label, scopes }),
      });
      show("#api-key-result", payload.key ? "Key created: " + payload.key + " — copy it now. It will not show again." : (payload.message || "Key created."), false);
      // No reload here: the plain key is shown once and must stay on the
      // page until the user copies it. The list refreshes on next visit.
    } catch (error) {
      show("#api-key-result", "Could not create the key. " + (error.message || ""), true);
      button.disabled = false;
    }
  });

  document.querySelectorAll("[data-api-key-revoke]").forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const payload = await window.BeaconApi.request("/api/me/api-keys/" + button.dataset.apiKeyRevoke + "/revoke", { method: "POST", body: "{}" });
        show("#api-key-result", payload.message || "Key revoked.", false);
        reloadLater();
      } catch (error) {
        show("#api-key-result", "Could not revoke the key. " + (error.message || ""), true);
        button.disabled = false;
      }
    });
  });

  document.querySelectorAll("[data-notice-read]").forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await window.BeaconApi.request("/api/me/notifications/read", {
          method: "POST",
          body: JSON.stringify({ notification_id: Number(button.dataset.noticeRead) }),
        });
        show("#notice-result", "Notice marked read.", false);
        reloadLater();
      } catch (error) {
        show("#notice-result", "Could not mark the notice read. " + (error.message || ""), true);
        button.disabled = false;
      }
    });
  });

  document.querySelector("#notices-read-all")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const payload = await window.BeaconApi.request("/api/me/notifications/read-all", { method: "POST", body: "{}" });
      show("#notice-result", payload.message || "All notices marked read.", false);
      reloadLater();
    } catch (error) {
      show("#notice-result", "Could not mark all read. " + (error.message || ""), true);
      button.disabled = false;
    }
  });

  const mfaShow = (id, text, isError) => show(id, text, isError);

  document.querySelector("#mfa-setup")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const payload = await window.BeaconApi.request("/api/me/mfa/setup", { method: "POST", body: "{}" });
      mfaShow("#mfa-setup-result", "Secret: " + payload.secret + " | URI: " + payload.otpauth_uri + " | Recovery codes: " + payload.recovery_codes.join(", "), false);
      document.querySelector("#mfa-verify-block").hidden = false;
    } catch (error) {
      mfaShow("#mfa-setup-result", "Could not set up MFA. " + (error.message || ""), true);
      button.disabled = false;
    }
  });

  document.querySelector("#mfa-verify")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const code = document.querySelector("#mfa-verify-code")?.value || "";
      const payload = await window.BeaconApi.request("/api/me/mfa/verify-setup", { method: "POST", body: JSON.stringify({ code }) });
      mfaShow("#mfa-setup-result", payload.message || payload.status || "MFA enabled.", false);
      document.querySelector("#mfa-verify-block").hidden = true;
    } catch (error) {
      mfaShow("#mfa-setup-result", "Verification failed. " + (error.message || ""), true);
      button.disabled = false;
    }
  });

  document.querySelector("#mfa-disable")?.addEventListener("click", () => {
    document.querySelector("#mfa-disable-block").hidden = false;
  });

  document.querySelector("#mfa-disable-confirm")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const code = document.querySelector("#mfa-disable-code")?.value || "";
      const payload = await window.BeaconApi.request("/api/me/mfa/disable", { method: "POST", body: JSON.stringify({ code }) });
      mfaShow("#mfa-setup-result", payload.status || "MFA disabled.", false);
      document.querySelector("#mfa-disable-block").hidden = true;
    } catch (error) {
      mfaShow("#mfa-setup-result", "Could not disable MFA. " + (error.message || ""), true);
      button.disabled = false;
    }
  });

  const goalList = document.querySelector("#goal-list");
  const goalStatus = document.querySelector("#goal-status");
  const renderGoals = (goals) => {
    if (!goalList) return;
    goalList.replaceChildren();
    (goals || []).forEach((goal) => {
      const row = document.createElement("div");
      row.className = "row-between";
      const text = document.createElement("span");
      const pct = goal.target_value ? Math.round((Number(goal.current_value) / Number(goal.target_value)) * 100) : 0;
      text.textContent = `${goal.title}: ${goal.current_value}/${goal.target_value} ${goal.unit || ""} (${pct}%)`;
      row.appendChild(text);
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn btn--sm btn--danger";
      del.textContent = "Delete";
      del.addEventListener("click", async () => {
        await window.BeaconApi.request(`/api/goals/${goal.id}`, { method: "DELETE", write: true });
        loadGoals();
      });
      row.appendChild(del);
      goalList.appendChild(row);
    });
  };
  const loadGoals = () => {
    if (!goalList) return;
    window.BeaconApi.request("/api/goals")
      .then((data) => renderGoals(data.goals))
      .catch(() => { if (goalStatus) goalStatus.textContent = "Could not load goals."; });
  };
  document.querySelector("#goal-add")?.addEventListener("click", async () => {
    const title = document.querySelector("#goal-title")?.value.trim();
    const target = Number(document.querySelector("#goal-target")?.value);
    const current = Number(document.querySelector("#goal-current")?.value || 0);
    const unit = document.querySelector("#goal-unit")?.value.trim() || "";
    if (!title || !Number.isFinite(target) || target <= 0) {
      if (goalStatus) goalStatus.textContent = "Enter a goal title and a positive target.";
      return;
    }
    try {
      await window.BeaconApi.request("/api/goals", { method: "POST", write: true, body: JSON.stringify({ title, target_value: target, current_value: current, unit }) });
      if (goalStatus) goalStatus.textContent = "Goal added. Goals are informational only.";
      loadGoals();
    } catch (error) {
      if (goalStatus) goalStatus.textContent = error.message || "Could not add the goal.";
    }
  });
  loadGoals();

  const sessionList = document.querySelector("#session-list");
  const sessionStatus = document.querySelector("#session-status");
  const loadSessions = () => {
    if (!sessionList) return;
    window.BeaconApi.request("/api/me/sessions")
      .then((data) => {
        sessionList.replaceChildren();
        (data.items || []).forEach((item) => {
          const row = document.createElement("div");
          row.className = "row-between";
          const text = document.createElement("span");
          text.textContent = `${item.device_name || "Session"} — ${item.created_at || ""}${item.current ? " (this session)" : ""}`;
          row.appendChild(text);
          sessionList.appendChild(row);
        });
      })
      .catch(() => { if (sessionStatus) sessionStatus.textContent = "Could not load sessions."; });
  };
  document.querySelector("#revoke-other-sessions")?.addEventListener("click", async () => {
    try {
      const answer = await window.BeaconApi.request("/api/me/sessions/revoke-others", { method: "POST", write: true });
      if (sessionStatus) sessionStatus.textContent = `Revoked ${answer.revoked || 0} other session(s).`;
      loadSessions();
    } catch (error) {
      if (sessionStatus) sessionStatus.textContent = error.message || "Could not revoke sessions.";
    }
  });
  loadSessions();

  const auditList = document.querySelector("#audit-list");
  const auditStatus = document.querySelector("#audit-status");
  const loadAudit = () => {
    if (!auditList) return;
    const params = new URLSearchParams();
    const action = document.querySelector("#audit-action")?.value.trim();
    const resource = document.querySelector("#audit-resource")?.value.trim();
    if (action) params.set("action", action);
    if (resource) params.set("resource_type", resource);
    window.BeaconApi.request("/api/me/audit?" + params.toString())
      .then((data) => {
        auditList.replaceChildren();
        (data.items || []).forEach((item) => {
          const row = document.createElement("div");
          row.className = "row-between";
          const text = document.createElement("span");
          text.textContent = `${item.created_at || ""} ${item.action} ${item.resource_type || ""} ${item.resource_id || ""} (${item.result || ""})`;
          row.appendChild(text);
          auditList.appendChild(row);
        });
        if (auditStatus) auditStatus.textContent = `${(data.items || []).length} event(s).`;
      })
      .catch(() => { if (auditStatus) auditStatus.textContent = "Could not load audit events."; });
  };
  document.querySelector("#audit-search")?.addEventListener("click", loadAudit);
  loadAudit();
})();
