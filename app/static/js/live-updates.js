(() => {
  "use strict";
  const status = document.querySelector("[data-live-status]");
  if (typeof EventSource === "function") {
    try {
      const source = new EventSource("/api/stream");
      source.addEventListener("heartbeat", () => {
        if (status) status.textContent = "Live";
      });
      source.addEventListener("update", () => {
        if (status) status.textContent = "Live";
      });
      source.onerror = () => {
        source.close();
        startPolling();
      };
      return;
    } catch (error) {
      // Fall through to polling.
    }
  }
  function startPolling() {
    if (status) status.textContent = "Polling";
    window.setInterval(() => {
      fetch("/api/ui/summary", { credentials: "same-origin" }).catch(() => {});
    }, 10000);
  }
  startPolling();
})();
