(() => {
  const show = (id, text, isError) => {
    const node = document.querySelector(id);
    if (!node) return;
    node.textContent = text;
    node.classList.toggle("is-error", Boolean(isError));
    node.scrollIntoView({ block: "center", behavior: "smooth" });
  };
  const reloadLater = () => window.setTimeout(() => window.location.reload(), 3000);

  document.querySelector("#api-key-create")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const label = document.querySelector("#api-key-label")?.value || "My key";
      const payload = await window.BeaconApi.request("/api/me/api-keys", {
        method: "POST",
        body: JSON.stringify({ label }),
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
})();
