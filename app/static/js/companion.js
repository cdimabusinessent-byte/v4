(() => {
  const form = document.getElementById("companion-form");
  if (!form) return;

  const state = {
    conversationId: null,
    conversations: [],
    messages: [],
    sending: false,
  };
  const app = document.getElementById("companion-app");
  const transcript = document.getElementById("companion-transcript");
  const list = document.getElementById("companion-conversations");
  const status = document.getElementById("companion-status");
  const sendButton = document.getElementById("companion-send");
  const messageInput = document.getElementById("companion-message");
  const modeFilter = document.getElementById("companion-mode-filter");
  const contextStatus = document.getElementById("companion-context-status");

  const escapeHtml = (value) => {
    const div = document.createElement("div");
    div.textContent = String(value ?? "");
    return div.innerHTML;
  };

  const hasValue = (value) => value !== null && value !== undefined && value !== "";

  const setStatus = (text, kind = "") => {
    status.textContent = text || "";
    status.dataset.kind = kind;
    status.classList.toggle("is-visible", Boolean(text));
    status.classList.toggle("is-error", kind === "error");
  };

  const timeLabel = (value) => (value ? String(value).slice(0, 16).replace("T", " ") : "");

  const fmtNumber = (value, digits = 2) => {
    if (!hasValue(value)) return "Not available";
    const number = Number(value);
    if (!Number.isFinite(number)) return "Not available";
    return number.toLocaleString(undefined, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  };

  const fmtSigned = (value, digits = 2) => {
    if (!hasValue(value)) return "Not available";
    const number = Number(value);
    if (!Number.isFinite(number)) return "Not available";
    const text = number.toLocaleString(undefined, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
    return (number > 0 ? "+" : "") + text;
  };

  const fmtPct = (value) => {
    if (!hasValue(value)) return "Not available";
    const number = Number(value);
    if (!Number.isFinite(number)) return "Not available";
    return number.toFixed(2) + "%";
  };

  const fmtText = (value) => (hasValue(value) ? escapeHtml(String(value)) : "Not available");

  const notAvailable = (reason) =>
    '<p class="companion-missing"><strong>Not available.</strong> ' + escapeHtml(reason || "No data was returned.") + "</p>";

  const factRows = (rows) =>
    '<dl class="companion-fact-grid">' +
    rows
      .map(([label, value]) => "<div><dt>" + escapeHtml(label) + "</dt><dd>" + value + "</dd></div>")
      .join("") +
    "</dl>";

  const setBlock = (key, html, options = {}) => {
    const card = document.querySelector('[data-context-block="' + key + '"]');
    if (!card) return;
    const body = card.querySelector("[data-context-body]");
    if (body) body.innerHTML = html;
    const staleBadge = card.querySelector("[data-context-stale]");
    if (staleBadge) staleBadge.hidden = !options.stale;
    const meta = card.querySelector("[data-context-meta]");
    if (meta) {
      const asOf = options.asOf;
      meta.innerHTML = asOf
        ? 'As of: <time datetime="' + escapeHtml(asOf) + '">' + escapeHtml(timeLabel(asOf)) + "</time>"
        : "As of: Not available";
    }
  };

  const setOverall = (asOf, stale) => {
    const staleBadge = document.querySelector("[data-context-overall-stale]");
    if (staleBadge) staleBadge.hidden = !stale;
    const label = document.querySelector("[data-context-overall-as-of]");
    if (label) {
      label.innerHTML = asOf
        ? 'As of: <time datetime="' + escapeHtml(asOf) + '">' + escapeHtml(timeLabel(asOf)) + "</time>"
        : "As of: Not available";
    }
  };

  function renderContext(data) {
    if (contextStatus) contextStatus.hidden = true;
    setOverall(data.as_of, Boolean(data.stale));

    const account = data.account || {};
    if (!account.source) {
      setBlock("account", notAvailable("Beacon has no ledger or paper account for this workspace."), {
        stale: true,
      });
    } else {
      setBlock(
        "account",
        factRows([
          ["Equity", fmtNumber(account.equity)],
          ["Balance", fmtNumber(account.balance)],
          ["Day P&L", fmtSigned(account.day_pnl)],
          ["Loss streak", hasValue(account.loss_streak) ? escapeHtml(account.loss_streak) : "Not available"],
        ]),
        { asOf: account.as_of, stale: Boolean(account.stale) }
      );
    }

    if (!Array.isArray(data.positions)) {
      setBlock("positions", notAvailable("The context has no open positions block."), { stale: true });
    } else if (!data.positions.length) {
      setBlock("positions", '<p class="companion-missing">No open positions.</p>', {
        asOf: data.as_of,
        stale: false,
      });
    } else {
      setBlock(
        "positions",
        '<ul class="companion-list">' +
          data.positions
            .map(
              (item) =>
                "<li><strong>" +
                fmtText(item.symbol) +
                "</strong> · " +
                fmtText(item.stage) +
                " · Entry " +
                fmtNumber(item.entry, 5) +
                " · Stop " +
                fmtNumber(item.stop, 5) +
                " · Target " +
                fmtNumber(item.target, 5) +
                " · Qty " +
                fmtNumber(item.quantity, 2) +
                "</li>"
            )
            .join("") +
          "</ul>",
        { asOf: data.as_of, stale: false }
      );
    }

    const risk = data.risk;
    if (!risk) {
      setBlock("risk", notAvailable("The context has no risk block."), { stale: true });
    } else {
      const filled = hasValue(risk.used_pct_today);
      setBlock(
        "risk",
        factRows([
          ["Used today", fmtPct(risk.used_pct_today)],
          ["Daily loss limit", fmtPct(risk.daily_loss_limit_pct)],
          ["Weekly loss limit", fmtPct(risk.weekly_loss_limit_pct)],
          ["Max consecutive losses", hasValue(risk.max_consecutive_losses) ? escapeHtml(risk.max_consecutive_losses) : "Not available"],
          ["Halt", risk.halt ? "On" : "Off"],
          ["Automation", risk.automation ? "On" : "Off"],
        ]) +
          (filled
            ? ""
            : '<p class="companion-missing">Risk used today: Not available. Beacon has no ledger value for today.</p>'),
        { asOf: risk.as_of, stale: Boolean(risk.stale) }
      );
    }

    const market = data.market;
    if (!market || market.available !== true) {
      setBlock(
        "market",
        notAvailable((market && market.reason) || "No market snapshot is available for this symbol."),
        { stale: true }
      );
    } else {
      setBlock(
        "market",
        factRows([
          ["Symbol", fmtText(market.symbol)],
          ["Price", fmtNumber(market.price, 5)],
          ["RSI", fmtNumber(market.rsi, 2)],
          ["Regime", fmtText(market.regime)],
          ["Action", fmtText(market.suggested_action)],
          ["Confidence", fmtNumber(market.confidence, 2)],
          ["Macro bias", fmtNumber(market.macro_bias, 2)],
        ]) +
          (Array.isArray(market.gate_reasons) && market.gate_reasons.length
            ? '<p class="companion-missing">Gates: ' + escapeHtml(market.gate_reasons.join("; ")) + "</p>"
            : ""),
        { asOf: market.as_of, stale: Boolean(market.stale) }
      );
    }

    if (!Array.isArray(data.signals)) {
      setBlock("signals", notAvailable("The context has no active signals block."), { stale: true });
    } else if (!data.signals.length) {
      setBlock("signals", '<p class="companion-missing">No active signals.</p>', {
        asOf: data.as_of,
        stale: false,
      });
    } else {
      setBlock(
        "signals",
        '<ul class="companion-list">' +
          data.signals
            .map(
              (item) =>
                "<li><strong>" +
                fmtText(item.symbol) +
                "</strong> · " +
                fmtText(item.signal || item.direction) +
                " · Confidence " +
                fmtNumber(item.confidence, 2) +
                " · " +
                fmtText(item.outcome) +
                "</li>"
            )
            .join("") +
          "</ul>",
        { asOf: data.as_of, stale: false }
      );
    }
  }

  function renderContextError(reason) {
    const message = reason || "The context endpoint did not answer.";
    if (contextStatus) {
      contextStatus.hidden = false;
      contextStatus.innerHTML = "<strong>Context unavailable.</strong> " + escapeHtml(message);
    }
    setOverall(null, true);
    ["account", "positions", "risk", "market", "signals"].forEach((key) => {
      setBlock(key, notAvailable(message), { stale: true });
    });
  }

  async function loadContext() {
    try {
      const symbol = (app && app.dataset.companionSymbol ? app.dataset.companionSymbol : "").trim();
      const base = (app && app.dataset.companionContextUrl) || "/api/companion/context";
      const url = symbol ? base + "?symbol=" + encodeURIComponent(symbol) : base;
      const data = await window.BeaconApi.request(url);
      renderContext(data || {});
    } catch (error) {
      renderContextError(error.message);
    }
  }

  async function copyAnswer(index) {
    const item = state.messages[index];
    if (!item) return;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(item.content);
      } else {
        const area = document.createElement("textarea");
        area.value = item.content;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        area.remove();
      }
      setStatus("Answer copied.");
    } catch (error) {
      setStatus("Could not copy the answer.", "error");
    }
  }

  function renderMessages(messages) {
    state.messages = messages;
    if (!messages.length) {
      transcript.innerHTML = '<p class="muted">No messages yet. Ask a question to start.</p>';
      return;
    }
    transcript.innerHTML = messages
      .map((item, index) => {
        const role = item.role === "user" ? "user" : "assistant";
        const who = role === "user" ? "You" : "Beacon AI";
        const copy =
          role === "assistant"
            ? '<button class="btn btn--sm btn--ghost chat-copy" type="button" data-copy-message="' +
              index +
              '" aria-label="Copy answer">Copy</button>'
            : "";
        return (
          '<div class="chat-bubble chat-bubble--' +
          role +
          '">' +
          '<div class="chat-bubble__head"><span class="chat-role">' +
          who +
          "</span>" +
          copy +
          "</div>" +
          "<p>" +
          escapeHtml(item.content) +
          "</p>" +
          '<time datetime="' +
          escapeHtml(item.created_at || "") +
          '">' +
          escapeHtml(timeLabel(item.created_at)) +
          "</time>" +
          "</div>"
        );
      })
      .join("");
    transcript.querySelectorAll("[data-copy-message]").forEach((button) => {
      button.addEventListener("click", () => copyAnswer(Number(button.dataset.copyMessage)));
    });
    transcript.scrollTop = transcript.scrollHeight;
  }

  async function openConversation(conversationId) {
    state.conversationId = conversationId;
    setStatus("");
    try {
      const data = await window.BeaconApi.request("/api/companion/conversations/" + conversationId);
      renderMessages(data.messages || []);
    } catch (error) {
      setStatus(error.message || "Could not load this conversation.", "error");
    }
  }

  function renderConversations() {
    const filter = modeFilter ? modeFilter.value : "";
    const conversations = state.conversations.filter((item) => !filter || item.mode === filter);
    if (!state.conversations.length) {
      list.textContent = "No conversations yet.";
      return;
    }
    if (!conversations.length) {
      list.textContent = "No conversations in this mode.";
      return;
    }
    list.innerHTML = conversations
      .map(
        (item) =>
          '<button class="btn btn--sm companion-thread' +
          (item.id === state.conversationId ? " is-active" : "") +
          '" type="button" data-conversation-id="' +
          item.id +
          '">' +
          escapeHtml(item.title || "Conversation") +
          "</button>"
      )
      .join("");
    list.querySelectorAll("[data-conversation-id]").forEach((button) => {
      button.addEventListener("click", () => openConversation(Number(button.dataset.conversationId)));
    });
  }

  async function loadConversations() {
    try {
      const data = await window.BeaconApi.request("/api/companion/conversations");
      state.conversations = data.conversations || [];
      renderConversations();
    } catch (error) {
      list.textContent = error.message || "Could not load conversations.";
    }
  }

  async function sendMessage() {
    const message = messageInput.value.trim();
    if (!message || state.sending) return;
    state.sending = true;
    sendButton.disabled = true;
    sendButton.textContent = "Thinking…";
    setStatus("Beacon AI is reading your data.");
    try {
      const data = await window.BeaconApi.request("/api/companion/messages", {
        method: "POST",
        idempotencyKey: "companion-" + (state.conversationId || "new"),
        body: {
          message,
          conversation_id: state.conversationId,
          mode: document.getElementById("companion-mode").value,
          personality: document.getElementById("companion-personality").value,
        },
      });
      state.conversationId = data.conversation_id;
      messageInput.value = "";
      setStatus("");
      await openConversation(state.conversationId);
      await loadConversations();
      loadContext();
    } catch (error) {
      const text = error.message || "The companion did not answer.";
      const unavailable = !error.status || error.status === 503;
      await loadConversations();
      if (!state.conversationId) {
        const first = list.querySelector("[data-conversation-id]");
        if (first) await openConversation(Number(first.dataset.conversationId));
      }
      setStatus(unavailable ? "Companion unavailable. " + text : text, "error");
    } finally {
      state.sending = false;
      sendButton.disabled = false;
      sendButton.textContent = "Send";
    }
  }

  const drawerPairs = [
    {
      button: document.getElementById("companion-open-conversations"),
      panel: document.getElementById("companion-conversations-panel"),
    },
    {
      button: document.getElementById("companion-open-context"),
      panel: document.getElementById("companion-context-panel"),
    },
  ];
  const backdrop = document.getElementById("companion-drawer-backdrop");

  function closeDrawers(returnFocus = true) {
    let focusTarget = null;
    drawerPairs.forEach((pair) => {
      if (!pair.panel || !pair.button) return;
      if (pair.panel.classList.contains("is-open")) focusTarget = pair.button;
      pair.panel.classList.remove("is-open");
      pair.button.setAttribute("aria-expanded", "false");
    });
    if (backdrop) backdrop.hidden = true;
    if (returnFocus && focusTarget) focusTarget.focus();
  }

  function openDrawer(pair) {
    closeDrawers(false);
    if (!pair.panel || !pair.button) return;
    pair.panel.classList.add("is-open");
    pair.button.setAttribute("aria-expanded", "true");
    if (backdrop) backdrop.hidden = false;
    const close = pair.panel.querySelector("[data-companion-drawer-close]");
    if (close) close.focus();
  }

  drawerPairs.forEach((pair) => {
    if (!pair.panel || !pair.button) return;
    pair.button.addEventListener("click", () => {
      if (pair.panel.classList.contains("is-open")) closeDrawers();
      else openDrawer(pair);
    });
    const close = pair.panel.querySelector("[data-companion-drawer-close]");
    if (close) {
      close.addEventListener("click", () => {
        closeDrawers();
        pair.button.focus();
      });
    }
  });
  if (backdrop) backdrop.addEventListener("click", () => closeDrawers());
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const open = drawerPairs.some((pair) => pair.panel && pair.panel.classList.contains("is-open"));
    if (open) closeDrawers();
  });
  const desktop = window.matchMedia("(min-width: 1024px)");
  const handleDesktop = () => {
    if (desktop.matches) closeDrawers(false);
  };
  if (desktop.addEventListener) desktop.addEventListener("change", handleDesktop);
  else if (desktop.addListener) desktop.addListener(handleDesktop);

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage();
  });

  document.querySelectorAll("[data-companion-suggest]").forEach((button) => {
    button.addEventListener("click", () => {
      messageInput.value = button.dataset.companionSuggest;
      messageInput.focus();
    });
  });

  if (modeFilter) modeFilter.addEventListener("change", renderConversations);

  const newButton = document.getElementById("companion-new");
  if (newButton) {
    newButton.addEventListener("click", () => {
      state.conversationId = null;
      setStatus("");
      renderMessages([]);
      messageInput.focus();
      closeDrawers(false);
      loadConversations();
    });
  }

  loadConversations();
  loadContext();
})();
