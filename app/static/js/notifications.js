/* Topbar notification inbox: mark notices read and refresh the unread count. */
(() => {
  "use strict";

  const root = document.querySelector("[data-notice-inbox]");
  if (!root) return;

  const updateUnread = () => {
    const summary = root.querySelector("summary");
    const items = [...root.querySelectorAll("[data-notice-item]")];
    const unread = items.filter((item) => {
      const state = item.querySelector("[data-notice-state]");
      return state && state.textContent.trim() === "New";
    }).length;
    if (!summary) return;
    let badge = summary.querySelector(".badge");
    if (unread > 0) {
      if (!badge) {
        badge = document.createElement("span");
        badge.className = "badge badge--warning";
        summary.appendChild(document.createTextNode(" "));
        summary.appendChild(badge);
      }
      badge.textContent = String(unread);
    } else if (badge) {
      badge.remove();
    }
  };

  const markItemRead = (item) => {
    if (!item) return;
    const state = item.querySelector("[data-notice-state]");
    if (state) {
      state.textContent = "Read";
      state.className = "badge badge--info";
    }
    const button = item.querySelector("[data-notice-inbox-read]");
    if (button) {
      const wrap = document.createElement("span");
      button.replaceWith(wrap);
    }
    updateUnread();
  };

  root.addEventListener("click", async (event) => {
    const readButton = event.target.closest("[data-notice-inbox-read]");
    if (readButton) {
      const id = readButton.getAttribute("data-notice-inbox-read");
      readButton.disabled = true;
      try {
        await window.BeaconApi.request("/api/me/notifications/read", {
          method: "POST",
          body: { notification_id: Number(id) },
        });
        markItemRead(readButton.closest("[data-notice-item]"));
      } catch (error) {
        readButton.disabled = false;
      }
      return;
    }
    if (event.target.closest("[data-notice-inbox-read-all]")) {
      const button = event.target.closest("[data-notice-inbox-read-all]");
      button.disabled = true;
      try {
        await window.BeaconApi.request("/api/me/notifications/read-all", {
          method: "POST",
          body: {},
        });
        root.querySelectorAll("[data-notice-item]").forEach(markItemRead);
      } catch (error) {
        button.disabled = false;
      }
    }
  });
})();
