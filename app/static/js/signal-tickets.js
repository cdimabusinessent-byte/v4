(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const statusNode = $("signal-status");
  const previewCard = $("signal-preview-card");
  const confirmButton = $("signal-confirm");
  const createButton = $("signal-create");
  const listRoot = $("signal-ticket-list");
  let previewValid = false;
  let currentTicket = null;

  const say = (text, error) => {
    if (!statusNode) return;
    statusNode.textContent = text;
    statusNode.classList.toggle("is-error", Boolean(error));
  };

  const fields = () => ({
    symbol: $("signal-symbol")?.value || "",
    side: "BUY",
    order_type: "MARKET",
    reference_price: $("signal-reference-price")?.value || null,
    stop_loss: $("signal-stop-loss")?.value || null,
    take_profit: $("signal-take-profit")?.value || null,
    risk_pct: $("signal-risk-pct")?.value || null,
    source_label: $("signal-source-label")?.value || null,
    raw_text: $("signal-raw-text")?.value || "",
  });

  const renderPreview = (data) => {
    previewValid = Boolean(data && data.valid);
    if (previewCard) {
      previewCard.replaceChildren();
      const grid = document.createElement("dl");
      grid.className = "result-grid";
      const rows = [
        ["Pair", (data.normalized && data.normalized.symbol) || "—"],
        ["Side", "BUY (market)"],
        ["Lot size", data.lot_size ?? "—"],
        ["Risk in money", data.risk_amount ?? "—"],
        ["Notional", data.notional ?? "—"],
        ["Equity", data.equity ?? "—"],
        ["Entry", data.entry_price ?? "—"],
        ["Stop", (data.normalized && data.normalized.stop_loss) ?? "—"],
        ["Take profit", (data.normalized && data.normalized.take_profit) ?? "—"],
      ];
      rows.forEach(([term, value]) => {
        const dt = document.createElement("dt");
        dt.textContent = term;
        const dd = document.createElement("dd");
        dd.textContent = String(value);
        grid.append(dt, dd);
      });
      previewCard.appendChild(grid);
      const list = document.createElement("ul");
      list.className = "muted";
      (data.errors || []).forEach((item) => {
        const li = document.createElement("li");
        li.textContent = "Blocked: " + item;
        list.appendChild(li);
      });
      (data.warnings || []).forEach((item) => {
        const li = document.createElement("li");
        li.textContent = "Warning: " + item;
        list.appendChild(li);
      });
      previewCard.appendChild(list);
    }
    if (createButton) createButton.disabled = !previewValid;
    if (confirmButton) confirmButton.disabled = true;
  };

  const renderTickets = (tickets) => {
    if (!listRoot) return;
    listRoot.replaceChildren();
    if (!tickets.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No signal tickets yet.";
      listRoot.appendChild(p);
      return;
    }
    tickets.forEach((ticket) => {
      const row = document.createElement("div");
      row.className = "row-between";
      const text = document.createElement("span");
      text.textContent = `#${ticket.id} ${ticket.side} ${ticket.symbol} · ${ticket.lot_size ?? "—"} lots · risk ${ticket.risk_amount ?? "—"} · ${ticket.status}`;
      row.appendChild(text);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn btn--sm";
      button.textContent = ticket.status === "DRAFT" ? "Select" : "View";
      button.addEventListener("click", () => {
        currentTicket = ticket;
        if (confirmButton) confirmButton.disabled = ticket.status !== "DRAFT";
        say("Ticket selected. Confirm is required to send.", false);
      });
      row.appendChild(button);
      listRoot.appendChild(row);
    });
  };

  const loadTickets = async () => {
    try {
      const data = await window.BeaconApi.request("/api/signal-tickets");
      renderTickets(data.tickets || []);
    } catch (error) {
      if (listRoot) listRoot.textContent = "Could not load tickets.";
    }
  };

  $("signal-parse")?.addEventListener("click", () => {
    const text = ($("signal-raw-text")?.value || "").toUpperCase();
    const symbolMatch = text.match(/\b[A-Z]{6}\b/);
    if (symbolMatch && $("signal-symbol")) $("signal-symbol").value = symbolMatch[0];
    const entry = text.match(/\b(?:ENTRY|PRICE|REF)\D{0,6}([0-9.]+)/);
    if (entry && $("signal-reference-price")) $("signal-reference-price").value = entry[1];
    const stop = text.match(/\b(?:STOP|SL)\D{0,6}([0-9.]+)/);
    if (stop && $("signal-stop-loss")) $("signal-stop-loss").value = stop[1];
    const target = text.match(/\b(?:TARGET|TP)\D{0,6}([0-9.]+)/);
    if (target && $("signal-take-profit")) $("signal-take-profit").value = target[1];
    say("Text parsed. Check the fields and preview.", false);
  });

  $("signal-preview")?.addEventListener("click", async () => {
    say("Building preview…", false);
    try {
      const data = await window.BeaconApi.request("/api/signal-tickets/preview", {
        method: "POST",
        body: JSON.stringify({ fields: fields(), raw_text: $("signal-raw-text")?.value || "" }),
      });
      renderPreview(data);
      say(data.valid ? "Preview ready. No order has been placed." : "Fix the blocked fields.", !data.valid);
    } catch (error) {
      renderPreview(null);
      say(error.message || "Could not build the preview.", true);
    }
  });

  $("signal-opt-in")?.addEventListener("change", async (event) => {
    try {
      const answer = await window.BeaconApi.request("/api/signal-tickets/settings", {
        method: "PUT",
        write: true,
        body: JSON.stringify({ enabled: event.target.checked }),
      });
      say(answer.manual_signal_enabled ? "Workspace opted in. Live sending still needs the server flag." : "Workspace opted out.", false);
    } catch (error) {
      event.target.checked = !event.target.checked;
      say(error.message || "Could not update the opt-in.", true);
    }
  });

  createButton?.addEventListener("click", async () => {
    say("Creating draft…", false);
    try {
      const data = await window.BeaconApi.request("/api/signal-tickets/draft", {
        method: "POST",
        write: true,
        body: JSON.stringify({ fields: fields(), raw_text: $("signal-raw-text")?.value || "" }),
      });
      currentTicket = data.ticket;
      if (confirmButton) confirmButton.disabled = false;
      say("Draft created. Review it and confirm to send.", false);
      loadTickets();
    } catch (error) {
      say(error.message || "Could not create the draft.", true);
    }
  });

  confirmButton?.addEventListener("click", async () => {
    if (!currentTicket) return;
    confirmButton.disabled = true;
    try {
      const data = await window.BeaconApi.request(`/api/signal-tickets/${currentTicket.id}/confirm`, {
        method: "POST",
        write: true,
      });
      currentTicket = data.ticket;
      say(data.notice || "Ticket processed.", false);
      loadTickets();
    } catch (error) {
      say(error.message || "Ticket could not be confirmed.", true);
    }
  });

  loadTickets();
})();
