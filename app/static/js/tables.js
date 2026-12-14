(() => {
  "use strict";

  // Label every cell from its header so phones can stack rows as cards.
  function labelCells(table) {
    const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
    if (!heads.length) return;
    table.querySelectorAll("tbody tr").forEach((row) => {
      [...row.children].forEach((cell, index) => {
        if (cell.tagName !== "TD" || cell.hasAttribute("colspan") || !heads[index]) return;
        cell.dataset.label = heads[index];
      });
    });
    // Stack even an empty table so the header row does not overflow on a phone.
    table.dataset.stacked = "true";
  }
  // --- Client-side filters ---
  // The filter input keeps the text the operator typed; only the rows change.
  function applyFilter(input) {
    const table = document.querySelector(input.dataset.tableFilter);
    if (!table) return;
    const query = input.value.trim().toLowerCase();
    table.querySelectorAll("tbody tr").forEach((row) => { row.hidden = Boolean(query) && !row.textContent.toLowerCase().includes(query); });
  }
  function refresh() {
    document.querySelectorAll("table.data-table").forEach(labelCells);
    document.querySelectorAll("[data-table-filter]").forEach(applyFilter);
  }
  document.querySelectorAll("table.data-table").forEach(labelCells);
  document.querySelectorAll("[data-table-filter]").forEach((input) => {
    if (document.querySelector(input.dataset.tableFilter)) input.addEventListener("input", () => applyFilter(input));
  });
  // --- Tabs (unchanged) ---------------------------------------------------
  document.querySelectorAll("[data-tabs]").forEach((tabs) => {
    const buttons = tabs.querySelectorAll("[role=tab]");
    buttons.forEach((button) => button.addEventListener("click", () => {
      buttons.forEach((item) => item.setAttribute("aria-selected", String(item === button)));
      document.querySelectorAll(`[data-tab-group="${tabs.dataset.tabs}"]`).forEach((panel) => { panel.hidden = panel.id !== button.getAttribute("aria-controls"); });
    }));
  });

  // --- Paged journal tables (UI-3) ----------------------------------------
  // Server paging through /api/ui/journals/{dataset}. The browser shows
  // what the server sends, cell by cell, and never computes a new value.
  // A missing value is an em dash, never a zero.
  const dash = "—";
  const text = (value) => (value === null || value === undefined || value === "" ? dash : String(value));
  const num = (value, format) => {
    if (value === null || value === undefined || value === "") return dash;
    const n = Number(value);
    return Number.isFinite(n) ? format(n) : dash;
  };
  const two = (v) => num(v, (n) => n.toFixed(2));
  const four = (v) => num(v, (n) => n.toFixed(4));
  const int = (v) => num(v, (n) => String(Math.trunc(n)));
  const pct1 = (v) => num(v, (n) => n.toFixed(1) + "%");
  const pct4 = (v) => num(v, (n) => n.toFixed(4) + "%");
  const when = (value) => {
    if (!value) return dash;
    const s = String(value);
    return s.includes("T") ? s.replace("T", " ").slice(0, 19) : s;
  };
  const badge = (label, tone) => {
    const span = document.createElement("span");
    span.className = "badge badge--" + tone;
    span.textContent = label;
    return span;
  };
  const cell = (value, className) => {
    const td = document.createElement("td");
    if (className) td.className = className;
    if (typeof value === "string" || typeof value === "number") td.textContent = value;
    else if (value) td.append(value);
    else td.textContent = dash;
    return td;
  };
  const timeCell = (value) => {
    const td = document.createElement("td");
    const time = document.createElement("time");
    time.setAttribute("datetime", String(value || ""));
    time.textContent = when(value);
    td.append(time);
    return td;
  };

  // One renderer per dataset. Keys are the server's projection keys.
  const RENDERERS = {
    executions(row) {
      const tone = ["FILLED", "SIMULATED"].includes(row.status) ? "confirmed" : ["QUEUED", "CLAIMED"].includes(row.status) ? "pending" : "failed";
      const side = document.createElement("strong");
      side.textContent = text(row.symbol);
      return [
        timeCell(row.created_at),
        cell(text(row.broker_position_id), "mono"),
        cell(side, "sticky-cell"),
        cell(text(row.side), "number"),
        cell(badge(text(row.status), tone)),
        cell(int(row.quantity), "number"),
        cell(two(row.intended_price), "number"),
        cell(two(row.fill_price), "number"),
        cell(pct4(row.slippage_pct), "number"),
        cell(two(row.fee_amount), "number"),
        cell(text(row.reconciliation_status)),
        cell(row.is_dry_run ? "Dry run" : "Broker"),
      ];
    },
    risk_decisions(row) {
      const symbol = document.createElement("strong");
      symbol.textContent = text(row.execution_symbol);
      return [
        timeCell(row.created_at),
        cell(text(row.account_scope)),
        cell(symbol, "sticky-cell"),
        cell(text(row.action)),
        cell(badge(row.approved ? "Approved" : "Rejected", row.approved ? "passed" : "rejected")),
        cell(text(row.reason)),
      ];
    },
    incidents(row) {
      const tone = row.severity === "CRITICAL" || row.severity === "ERROR" ? "critical" : row.severity === "WARNING" ? "warning" : "info";
      return [
        timeCell(row.created_at),
        cell(badge(text(row.severity), tone)),
        cell(text(row.category)),
        cell(text(row.status)),
        cell(text(row.message)),
        cell(text(row.actor)),
      ];
    },
    alerts(row) {
      const tone = row.status === "DELIVERED" ? "confirmed" : row.status === "FAILED" ? "failed" : "info";
      return [
        timeCell(row.created_at),
        cell(text(row.channel)),
        cell(badge(text(row.status), tone)),
        cell(int(row.attempts), "number"),
        cell(text(row.last_error)),
      ];
    },
    experiments(row) {
      const strategy = document.createElement("strong");
      strategy.textContent = text(row.strategy_id);
      const fingerprint = document.createElement("span");
      fingerprint.className = "hash";
      fingerprint.title = text(row.dataset_fingerprint);
      fingerprint.textContent = text(row.dataset_fingerprint);
      const artifact = document.createElement("span");
      artifact.className = "hash";
      artifact.title = text(row.artifact_hash);
      artifact.textContent = text(row.artifact_hash);
      return [
        timeCell(row.created_at),
        cell(strategy, "sticky-cell"),
        cell(text(row.evaluation_stage)),
        cell(fingerprint, "mono"),
        cell(artifact, "mono"),
        cell(text(row.scorecard_id)),
      ];
    },
  };

  const PAGE_SIZE = 25;

  function initPagedTable(section) {
    const table = section.querySelector("table[data-journal]");
    if (!table) return;
    const dataset = table.dataset.journal;
    const renderRow = RENDERERS[dataset];
    if (!renderRow) return;
    const tbody = table.querySelector("tbody");
    const filter = section.querySelector("[data-journal-filter]");
    const status = section.querySelector("[data-journal-status]");
    const prev = section.querySelector("[data-journal-prev]");
    const next = section.querySelector("[data-journal-next]");
    const pageInfo = section.querySelector("[data-journal-page]");

    let offset = 0;
    let total = 0;
    let query = "";
    let timer = null;
    let inFlight = false;

    const announce = (message) => {
      if (status) status.textContent = message;
    };

    async function load() {
      if (inFlight) return;
      inFlight = true;
      section.setAttribute("aria-busy", "true");
      announce(`Loading ${dataset.replace(/_/g, " ")}…`);
      try {
        const params = new URLSearchParams({
          limit: String(PAGE_SIZE),
          offset: String(offset),
          q: query,
        });
        const answer = await window.BeaconApi.request(`/api/ui/journals/${dataset}?${params}`);
        total = Number(answer.total || 0);
        const items = Array.isArray(answer.items) ? answer.items : [];
        tbody.replaceChildren();
        if (!items.length) {
          const tr = document.createElement("tr");
          const td = document.createElement("td");
          td.colSpan = table.querySelectorAll("thead th").length || 1;
          td.className = "empty-state empty-state--default";
          const message = document.createElement("span");
          message.className = "empty-state__message";
          message.textContent = query ? "No rows match this search." : "No rows yet.";
          td.append(message);
          tr.append(td);
          tbody.append(tr);
        } else {
          const headers = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
          for (const item of items) {
            const tr = document.createElement("tr");
            renderRow(item).forEach((tdNode, index) => {
              if (headers[index]) tdNode.setAttribute("data-label", headers[index]);
              tr.append(tdNode);
            });
            tbody.append(tr);
          }
        }
        const page = total ? Math.floor(offset / PAGE_SIZE) + 1 : 0;
        const pages = total ? Math.ceil(total / PAGE_SIZE) : 0;
        if (pageInfo) pageInfo.textContent = total ? `Page ${page} of ${pages} · ${total} row${total === 1 ? "" : "s"}` : "No rows";
        if (prev) prev.disabled = offset <= 0;
        if (next) next.disabled = offset + PAGE_SIZE >= total;
        announce(total ? `${total} row${total === 1 ? "" : "s"} in this journal.` : "No rows in this journal.");
      } catch (error) {
        // Keep the server-rendered first page visible. Say what failed.
        announce(`The list could not be refreshed. ${error.message || "Try again."}`);
      } finally {
        inFlight = false;
        section.removeAttribute("aria-busy");
      }
    }

    if (filter) {
      filter.addEventListener("input", () => {
        window.clearTimeout(timer);
        timer = window.setTimeout(() => {
          query = filter.value.trim();
          offset = 0;
          void load();
        }, 300);
      });
    }
    if (prev) prev.addEventListener("click", () => { offset = Math.max(0, offset - PAGE_SIZE); void load(); });
    if (next) next.addEventListener("click", () => { offset += PAGE_SIZE; void load(); });

    void load();
  }

  // Wire every panel that carries a paged journal.
  document.querySelectorAll("[data-journal-table]").forEach(initPagedTable);

  // --- Client-side filters for the remaining tables -----------------------
  // Market Intelligence and the client-side tables keep the old row-hide
  // behaviour. Paged tables above never use it.
  document.querySelectorAll("[data-table-filter]").forEach((input) => {
    if (input.closest("[data-journal-table]")) return; // server search owns it
    const table = document.querySelector(input.dataset.tableFilter);
    if (!table) return;
    input.addEventListener("input", () => {
      const query = input.value.trim().toLowerCase();
      table.querySelectorAll("tbody tr").forEach((row) => { row.hidden = query && !row.textContent.toLowerCase().includes(query); });
    });
  });
  // Fresh rows after a reconnect re-check need their card labels and filter again.
  window.BeaconTables = { refresh };
})();
