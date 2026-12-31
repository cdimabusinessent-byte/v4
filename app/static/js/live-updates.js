(() => {
  "use strict";
  const status = document.querySelector("[data-live-status]");
  const positions = document.querySelector("[data-live-positions]");
  const incidents = document.querySelector("[data-live-incidents]");
  const priceNode = document.querySelector("[data-mobile-quote-price]");
  const unreadNode = document.querySelector("[data-live-unread]");

  function applySummary(payload) {
    if (!payload || typeof payload !== "object") return;
    if (status) {
      status.textContent = payload.system_status ? String(payload.system_status) : "Live";
      status.className = "badge badge--" + (payload.system_status === "HEALTHY" ? "healthy" : payload.system_status === "CRITICAL" ? "critical" : "warning");
    }
    if (positions && payload.open_positions !== undefined && payload.open_positions !== null) {
      positions.textContent = String(payload.open_positions);
    }
    if (incidents && payload.incidents !== undefined && payload.incidents !== null) {
      incidents.textContent = String(payload.incidents);
    }
  }

  if (typeof EventSource === "function") {
    try {
      const source = new EventSource("/api/stream");
      const onUpdate = (event) => {
        try {
          applySummary(JSON.parse(event.data));
        } catch (error) {
          if (status) status.textContent = "Live";
        }
      };
      source.addEventListener("heartbeat", onUpdate);
      source.addEventListener("update", onUpdate);
      source.addEventListener("price", (event) => {
        try {
          const data = JSON.parse(event.data);
          if (priceNode && data && data.price !== undefined && data.price !== null) {
            priceNode.textContent = Number(data.price).toFixed(5);
          }
        } catch (error) {}
      });
      source.addEventListener("notifications", (event) => {
        try {
          const data = JSON.parse(event.data);
          if (unreadNode && data && data.unread_count !== undefined) {
            unreadNode.textContent = String(data.unread_count);
            unreadNode.hidden = Number(data.unread_count) <= 0;
          }
        } catch (error) {}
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
    const poll = () => {
      fetch("/api/ui/summary", { credentials: "same-origin" })
        .then((response) => (response.ok ? response.json() : null))
        .then((projection) => {
          if (!projection) return;
          applySummary({
            system_status: projection.system_health && projection.system_health.status,
            open_positions: projection.portfolio_risk && projection.portfolio_risk.open_managed_positions,
            incidents: projection.operations_summary && projection.operations_summary.open_incidents,
          });
        })
        .catch(() => {});
    };
    poll();
    window.setInterval(poll, 10000);
  }
  startPolling();
})();
