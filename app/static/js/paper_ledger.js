/* Paper Ledger: safe DOM rendering for paper accounts and cash entries. */
(() => {
  "use strict";

  const accountsRoot = document.querySelector("[data-paper-accounts]");
  const accountSelect = document.querySelector("#paper-account-select");
  const historyRoot = document.querySelector("#paper-history-list");
  const configSelect = document.querySelector("#paper-create-config");

  const say = (node, text, isError) => {
    if (!node) return;
    node.textContent = text;
    node.classList.add("is-visible");
    node.classList.toggle("is-error", Boolean(isError));
  };

  const make = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };

  const fmt = (value) => {
    const number = Number(value);
    return Number.isFinite(number) ? number.toFixed(2) : "0.00";
  };

  const accountId = () => (accountSelect ? accountSelect.value : "");

  const renderAccounts = (accounts, keepId) => {
    if (!accountsRoot) return;
    accountsRoot.replaceChildren();
    if (!accounts.length) {
      const empty = make("div", "empty-state");
      empty.appendChild(make("span", "empty-state__message", "No paper accounts yet."));
      empty.appendChild(make("span", "empty-state__step", "Create a user paper strategy config, then open a paper account below."));
      accountsRoot.appendChild(empty);
      return;
    }
    const spanClass =
      accounts.length === 1 ? "bento-card--12" : accounts.length === 2 ? "bento-card--6" : "bento-card--4";
    accounts.forEach((item) => {
      const pnl = Number(item.balance) - Number(item.initial_balance);
      const card = make("article", "bento-card " + spanClass);
      card.dataset.paperAccountCard = "";
      card.dataset.accountId = String(item.id);
      card.dataset.label = item.label || "";
      card.dataset.currency = item.currency || "";
      card.dataset.balance = String(item.balance);
      card.dataset.equity = String(item.equity);
      card.dataset.initialBalance = String(item.initial_balance);
      const head = make("header", "bento-card__head");
      const headText = make("div");
      headText.appendChild(make("span", "bento-eyebrow", "Paper account"));
      headText.appendChild(make("h3", "bento-title", item.label || "Paper account"));
      head.appendChild(headText);
      head.appendChild(make("span", "badge " + (pnl >= 0 ? "badge--healthy" : "badge--warning"), (pnl >= 0 ? "+" : "") + fmt(pnl)));
      card.appendChild(head);
      const body = make("div", "bento-card__body stack");
      const hero = make("div", "bento-metric bento-metric--hero");
      hero.appendChild(make("span", "bento-metric__label", "Balance"));
      hero.appendChild(make("b", "bento-metric__value", fmt(item.balance) + " " + (item.currency || "")));
      hero.appendChild(make("span", "bento-meta", "Equity " + fmt(item.equity) + " · Start " + fmt(item.initial_balance)));
      body.appendChild(hero);
      const tiles = make("div", "bento-metric-grid");
      const tile = (label, value) => {
        const node = make("div", "bento-tile");
        node.appendChild(make("span", "", label));
        node.appendChild(make("b", "", value));
        return node;
      };
      tiles.appendChild(tile("Equity", fmt(item.equity)));
      tiles.appendChild(tile("Start", fmt(item.initial_balance)));
      tiles.appendChild(tile("P&L", (pnl >= 0 ? "+" : "") + fmt(pnl)));
      body.appendChild(tiles);
      card.appendChild(body);
      const foot = make("footer", "bento-card__foot");
      const badges = make("div", "badge-row");
      badges.appendChild(make("span", "badge badge--info", "Simulated"));
      badges.appendChild(make("span", "badge", item.status || ""));
      foot.appendChild(badges);
      const pick = make("button", "btn btn--sm btn--ghost", "Select account");
      pick.type = "button";
      pick.dataset.paperPick = String(item.id);
      foot.appendChild(pick);
      card.appendChild(foot);
      accountsRoot.appendChild(card);
    });
    if (accountSelect) {
      const current = keepId || accountSelect.value;
      accountSelect.replaceChildren();
      accounts.forEach((item) => {
        const option = document.createElement("option");
        option.value = String(item.id);
        option.textContent = (item.label || "Paper account") + " · " + fmt(item.balance) + " " + (item.currency || "");
        accountSelect.appendChild(option);
      });
      if (current && accounts.some((item) => String(item.id) === String(current))) {
        accountSelect.value = String(current);
      }
    }
  };

  const refreshAccounts = async (keepId) => {
    try {
      const data = await window.BeaconApi.request("/api/paper-ledger/accounts");
      const accounts = data.accounts || [];
      renderAccounts(accounts, keepId);
      return accounts;
    } catch (error) {
      return null;
    }
  };

  const clearResult = (node) => {
    if (!node) return;
    node.textContent = "";
    node.classList.remove("is-visible", "is-error");
  };

  if (accountsRoot) {
    accountsRoot.addEventListener("click", (event) => {
      const button = event.target.closest("[data-paper-pick]");
      if (!button || !accountSelect) return;
      accountSelect.value = button.getAttribute("data-paper-pick") || "";
      accountSelect.scrollIntoView({ block: "center" });
    });
  }

  const journalResult = (text, isError) => {
    const node = document.querySelector("#paper-journal-result");
    if (node) say(node, text, isError);
  };

  const renderWeekly = (weekly) => {
    const root = document.querySelector("[data-paper-weekly]");
    if (!root || !weekly) return;
    root.replaceChildren();
    const card = (label, value) => {
      const item = make("div", "bento-tile");
      item.appendChild(make("span", "", label));
      item.appendChild(make("b", "", value));
      return item;
    };
    const brief = (trade) => {
      if (!trade) return "No closed trade";
      const value = (Number(trade.amount) >= 0 ? "+" : "") + fmt(trade.amount);
      const tags = trade.tags && trade.tags.length ? " · " + trade.tags.join(", ") : "";
      return value + tags;
    };
    root.appendChild(card("Closed trades (7 days)", String(weekly.trade_count || 0)));
    root.appendChild(card("Week P&L", (Number(weekly.net_pnl) >= 0 ? "+" : "") + fmt(weekly.net_pnl)));
    root.appendChild(card("Best trade", brief(weekly.best_trade)));
    root.appendChild(card("Worst trade", brief(weekly.worst_trade)));
    root.appendChild(card("Most-used tag", weekly.most_used_tag || "No tags yet"));
    const focus = document.querySelector("[data-paper-weekly-focus]");
    if (focus) focus.textContent = weekly.focus || "";
  };

  const renderCalendar = (month) => {
    const root = document.querySelector("[data-paper-calendar]");
    const label = document.querySelector("[data-paper-calendar-label]");
    if (!root || !month) return;
    if (label) label.textContent = month.label || "";
    root.replaceChildren();
    const table = make("table", "data-table");
    const head = document.createElement("thead");
    const headRow = document.createElement("tr");
    ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].forEach((day) => {
      headRow.appendChild(make("th", "", day));
    });
    head.appendChild(headRow);
    table.appendChild(head);
    const body = document.createElement("tbody");
    const cells = month.days || [];
    for (let index = 0; index < cells.length; index += 7) {
      const row = document.createElement("tr");
      cells.slice(index, index + 7).forEach((item) => {
        const cell = make("td", "number");
        if (item.day !== null && item.day !== undefined) {
          cell.appendChild(make("strong", "", String(item.day)));
          if (item.pnl !== null && item.pnl !== undefined) {
            const pnl = (Number(item.pnl) >= 0 ? "+" : "") + fmt(item.pnl);
            cell.appendChild(document.createTextNode(" " + pnl));
            cell.style.color = Number(item.pnl) >= 0 ? "var(--green)" : "var(--red)";
          }
        }
        row.appendChild(cell);
      });
      body.appendChild(row);
    }
    table.appendChild(body);
    root.appendChild(table);
  };

  const renderEquity = (curve) => {
    const chartRoot = document.querySelector("[data-paper-equity-chart]");
    const status = document.querySelector("#paper-equity-status");
    if (!chartRoot) return;
    chartRoot.replaceChildren();
    const points = Array.isArray(curve) ? curve : [];
    if (status) {
      status.textContent = points.length
        ? points.length + " ledger points. Simulated results."
        : "No ledger entries yet, so there is no equity curve.";
    }
    if (!points.length) return;
    const lib = window.LightweightCharts;
    if (lib && typeof lib.createChart === "function") {
      const chart = lib.createChart(chartRoot, {
        width: chartRoot.clientWidth || 300,
        height: 240,
        layout: { background: { color: "transparent" }, textColor: "#9db0c8" },
      });
      const series = chart.addLineSeries({ color: "#6cb2ff", lineWidth: 2 });
      series.setData(
        points
          .map((point) => ({ time: String(point.time || "").replace(" ", "T"), value: Number(point.value) }))
          .filter((point) => point.time && Number.isFinite(point.value))
      );
      chart.timeScale().fitContent();
      if (typeof ResizeObserver === "function") {
        const observer = new ResizeObserver(() => {
          const width = chartRoot.clientWidth;
          if (width > 0) chart.applyOptions({ width });
        });
        observer.observe(chartRoot);
      }
      return;
    }
    const list = make("p", "muted", "Chart library unavailable. Latest balance: " + fmt(points[points.length - 1].value) + ".");
    chartRoot.appendChild(list);
  };

  const loadJournal = async (id) => {
    if (!id) return;
    try {
      const data = await window.BeaconApi.request("/api/paper-ledger/accounts/" + encodeURIComponent(id) + "/journal");
      renderEquity(data.equity_curve || []);
      renderWeekly(data.weekly || {});
      renderCalendar(data.month || {});
    } catch (error) {
      const status = document.querySelector("#paper-equity-status");
      if (status) status.textContent = error.message || "Could not load the paper journal.";
      const root = document.querySelector("[data-paper-calendar]");
      if (root) root.replaceChildren(make("p", "muted", "Journal unavailable."));
    }
  };

  const journalEntryButton = document.querySelector("#paper-save-journal");
  if (journalEntryButton) {
    journalEntryButton.addEventListener("click", async () => {
      const id = accountId();
      const entryId = Number(document.querySelector("#paper-journal-entry-id")?.value || 0);
      const note = (document.querySelector("#paper-journal-note")?.value || "").trim();
      const tags = (document.querySelector("#paper-journal-tags")?.value || "").trim();
      if (!id) {
        journalResult("Choose an account first.", true);
        return;
      }
      if (!Number.isFinite(entryId) || entryId <= 0) {
        journalResult("Load history and choose Edit on a row, or enter an entry ID.", true);
        return;
      }
      journalEntryButton.disabled = true;
      try {
        await window.BeaconApi.request(
          "/api/paper-ledger/accounts/" + encodeURIComponent(id) + "/entries/" + encodeURIComponent(entryId),
          { method: "PATCH", body: { note, tags } }
        );
        journalResult("Saved the note and tags for entry #" + String(entryId) + ".");
        await loadJournal(id);
      } catch (error) {
        journalResult(error.message || "Could not save the note and tags.", true);
      } finally {
        journalEntryButton.disabled = false;
      }
    });
  }

  if (accountSelect) {
    accountSelect.addEventListener("change", () => {
      if (historyRoot) {
        historyRoot.replaceChildren(make("p", "muted", "No history loaded."));
      }
      loadJournal(accountSelect.value);
    });
  }

  const createButton = document.querySelector("#paper-create-account");
  if (createButton) {
    createButton.addEventListener("click", async () => {
      const result = document.querySelector("#paper-create-result");
      clearResult(result);
      if (!configSelect) {
        say(result, "Create a user paper strategy config first.", true);
        return;
      }
      const configId = Number(configSelect.value);
      const balance = Number(document.querySelector("#paper-create-balance")?.value || 10000);
      const label = (document.querySelector("#paper-create-label")?.value || "").trim();
      if (!Number.isFinite(configId) || configId <= 0) {
        say(result, "Choose a strategy config.", true);
        return;
      }
      if (!Number.isFinite(balance) || balance < 0) {
        say(result, "Enter a valid starting balance.", true);
        return;
      }
      createButton.disabled = true;
      try {
        const data = await window.BeaconApi.request("/api/paper-ledger/accounts", {
          method: "POST",
          body: {
            strategy_config_id: configId,
            initial_balance: balance,
            label: label || undefined,
          },
        });
        const account = data.account || {};
        const option = configSelect.querySelector('option[value="' + String(configId) + '"]');
        if (option) {
          option.disabled = true;
          option.textContent = (option.textContent || "").replace(" · account exists", "") + " · account exists";
        }
        say(result, "Paper account created: " + (account.label || "Paper account") + ".");
        await refreshAccounts(account.id);
      } catch (error) {
        say(result, error.message || "Could not create the paper account.", true);
      } finally {
        createButton.disabled = false;
      }
    });
  }

  const postButton = document.querySelector("#paper-post-entry");
  if (postButton) {
    postButton.addEventListener("click", async () => {
      const result = document.querySelector("#paper-entry-result");
      clearResult(result);
      const id = accountId();
      const kind = document.querySelector("#paper-entry-kind")?.value || "DEPOSIT";
      const amount = Number(document.querySelector("#paper-entry-amount")?.value || 0);
      const note = (document.querySelector("#paper-entry-note")?.value || "").trim();
      if (!id) {
        say(result, "Choose an account first.", true);
        return;
      }
      if (!Number.isFinite(amount) || amount === 0) {
        say(result, "Enter a non-zero amount.", true);
        return;
      }
      postButton.disabled = true;
      try {
        const data = await window.BeaconApi.request("/api/paper-ledger/accounts/" + encodeURIComponent(id) + "/entries", {
          method: "POST",
          body: {
            kind,
            amount,
            note: note || null,
            tags: (document.querySelector("#paper-entry-tags")?.value || "").trim() || null,
          },
        });
        const entry = data.entry || {};
        say(result, "Posted " + String(entry.kind || kind) + " of " + fmt(entry.amount) + ".");
        await refreshAccounts(id);
        await loadJournal(id);
      } catch (error) {
        say(result, error.message || "Could not post the entry.", true);
      } finally {
        postButton.disabled = false;
      }
    });
  }

  const closeButton = document.querySelector("#paper-close-position");
  if (closeButton) {
    closeButton.addEventListener("click", async () => {
      const result = document.querySelector("#paper-close-result");
      clearResult(result);
      const id = accountId();
      const symbol = (document.querySelector("#paper-close-symbol")?.value || "").trim();
      if (!id) {
        say(result, "Choose an account first.", true);
        return;
      }
      if (!symbol) {
        say(result, "Enter a symbol.", true);
        return;
      }
      closeButton.disabled = true;
      try {
        const data = await window.BeaconApi.request(
          "/api/paper-ledger/accounts/" + encodeURIComponent(id) + "/close?symbol=" + encodeURIComponent(symbol),
          { method: "POST" }
        );
        const outcome = data.result || {};
        if (outcome.closed) {
          const pnl = outcome.realized_pnl !== undefined ? " P&L " + fmt(outcome.realized_pnl) + "." : "";
          say(result, "Closed the paper position for " + symbol + "." + pnl);
        } else {
          say(result, "No open paper position for " + symbol + ".");
        }
        await refreshAccounts(id);
      } catch (error) {
        say(result, error.message || "Could not close the position.", true);
      } finally {
        closeButton.disabled = false;
      }
    });
  }

  const resetButton = document.querySelector("#paper-reset-account");
  if (resetButton) {
    resetButton.addEventListener("click", async () => {
      const result = document.querySelector("#paper-reset-result");
      clearResult(result);
      const id = accountId();
      if (!id) {
        say(result, "Choose an account first.", true);
        return;
      }
      const raw = (document.querySelector("#paper-reset-balance")?.value || "").trim();
      const body = {};
      if (raw !== "") {
        const value = Number(raw);
        if (!Number.isFinite(value) || value < 0) {
          say(result, "Enter a valid starting balance.", true);
          return;
        }
        body.initial_balance = value;
      }
      resetButton.disabled = true;
      try {
        const data = await window.BeaconApi.request("/api/paper-ledger/accounts/" + encodeURIComponent(id) + "/reset", {
          method: "POST",
          body,
        });
        const account = data.account || {};
        say(result, "Account reset to " + fmt(account.balance) + " " + (account.currency || "") + ".");
        await refreshAccounts(id);
      } catch (error) {
        say(result, error.message || "Could not reset the account.", true);
      } finally {
        resetButton.disabled = false;
      }
    });
  }

  const historyButton = document.querySelector("#paper-load-history");
  if (historyButton) {
    historyButton.addEventListener("click", async () => {
      const id = accountId();
      if (!historyRoot) return;
      if (!id) {
        historyRoot.replaceChildren(make("p", "muted", "Choose an account first."));
        return;
      }
      historyButton.disabled = true;
      try {
        const data = await window.BeaconApi.request(
          "/api/paper-ledger/accounts/" + encodeURIComponent(id) + "/entries"
        );
        const entries = data.entries || [];
        historyRoot.replaceChildren();
        if (!entries.length) {
          historyRoot.appendChild(make("p", "muted", "No entries."));
          return;
        }
        const table = make("table", "data-table");
        const head = document.createElement("thead");
        const headRow = document.createElement("tr");
        ["Time", "Kind", "Amount", "Balance after", "Note", "Tags", ""].forEach((label) => {
          headRow.appendChild(make("th", "", label));
        });
        head.appendChild(headRow);
        table.appendChild(head);
        const body = document.createElement("tbody");
        entries.forEach((entry) => {
          const row = document.createElement("tr");
          const when = String(entry.created_at || "").replace("T", " ").slice(0, 19);
          const tags = Array.isArray(entry.tags) && entry.tags.length ? entry.tags.join(", ") : "—";
          [when, entry.kind, fmt(entry.amount), fmt(entry.balance_after), entry.note || "—", tags].forEach((value) => {
            row.appendChild(make("td", "", value));
          });
          const cell = document.createElement("td");
          const edit = make("button", "btn btn--sm btn--ghost", "Edit");
          edit.type = "button";
          edit.addEventListener("click", () => {
            const entryId = document.querySelector("#paper-journal-entry-id");
            const noteInput = document.querySelector("#paper-journal-note");
            const tagsInput = document.querySelector("#paper-journal-tags");
            if (entryId) entryId.value = String(entry.id || "");
            if (noteInput) noteInput.value = entry.note || "";
            if (tagsInput) tagsInput.value = Array.isArray(entry.tags) ? entry.tags.join(", ") : "";
            noteInput?.focus();
          });
          cell.appendChild(edit);
          row.appendChild(cell);
          body.appendChild(row);
        });
        table.appendChild(body);
        historyRoot.appendChild(table);
      } catch (error) {
        historyRoot.replaceChildren(make("p", "muted", error.message || "Could not load history."));
      } finally {
        historyButton.disabled = false;
      }
    });
  }

  if (accountId()) {
    loadJournal(accountId());
  }
})();
