(() => {
  "use strict";
  const field = document.querySelector("#workspace-picker-field");
  const select = document.querySelector("#workspace-picker");
  if (!field || !select || !window.BeaconApi) return;

  const show = (text, isError) => {
    const node = document.querySelector("#global-result");
    if (!node) return;
    node.textContent = text;
    node.classList.add("is-visible");
    node.classList.toggle("is-error", Boolean(isError));
  };

  (async () => {
    try {
      const answer = await window.BeaconApi.request("/api/me/workspaces");
      sessionStorage.setItem("beacon.workspaces", JSON.stringify(answer.items || []));
      const items = answer.items || [];
      if (items.length < 2) return;
      select.textContent = "";
      for (const item of items) {
        const option = document.createElement("option");
        option.value = item.tenant_id;
        option.textContent = item.is_home ? `${item.name} (home)` : item.name;
        if (item.tenant_id === answer.current_tenant_id) option.selected = true;
        select.append(option);
      }
      field.hidden = false;
    } catch (_error) {
      field.hidden = true;
    }
  })();

  select.addEventListener("change", async () => {
    const target = select.value;
    if (!target) return;
    try {
      const answer = await window.BeaconApi.request("/api/me/workspaces/switch", {
        method: "POST",
        body: JSON.stringify({ tenant_id: target }),
      });
      if (answer && answer.csrf_token) sessionStorage.setItem("beacon.csrfToken", answer.csrf_token);
      window.location.reload();
    } catch (error) {
      show(error.message || "The workspace could not be switched.", true);
    }
  });
})();
