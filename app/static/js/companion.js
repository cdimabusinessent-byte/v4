(() => {
  const form = document.getElementById("companion-form");
  if (!form) return;

  const state = {
    conversationId: null,
    conversations: [],
    messages: [],
    sending: false,
    lastEventId: 0,
    course: null,
    courseLesson: null,
    courseResult: null,
  };
  const app = document.getElementById("companion-app");
  const transcript = document.getElementById("companion-transcript");
  const list = document.getElementById("companion-conversations");
  const status = document.getElementById("companion-status");
  const sendButton = document.getElementById("companion-send");
  const messageInput = document.getElementById("companion-message");
  const modeFilter = document.getElementById("companion-mode-filter");
  const coursePanel = document.getElementById("companion-course");
  const courseBody = document.getElementById("companion-course-body");
  const personalitySelect = document.getElementById("companion-personality");
  const knowledgeSelect = document.getElementById("companion-knowledge-level");
  const proactiveToggle = document.getElementById("companion-proactive-enabled");
  const contextStatus = document.getElementById("companion-context-status");
  const orbPresence = document.getElementById("companion-presence");
  const orbCanvas = document.getElementById("companion-orb");
  const orbLabel = document.getElementById("companion-orb-label");
  const typingIndicator = document.getElementById("companion-typing");
  const ORB_LABELS = { idle: "Idle", listening: "Listening", thinking: "Thinking", speaking: "Speaking", error: "Error", event: "Event" };
  let orb = null;
  const setOrbState = (next) => {
    const state =
      next === "listening" || next === "thinking" || next === "speaking" || next === "error" || next === "event"
        ? next
        : "idle";
    if (orbPresence) orbPresence.dataset.state = state;
    if (orbLabel) orbLabel.textContent = ORB_LABELS[state];
    if (orbCanvas) orbCanvas.setAttribute("aria-label", "Beacon AI presence: " + state);
    if (orb) orb.setState(state);
  };

  const escapeHtml = (value) => {
    const div = document.createElement("div");
    div.textContent = String(value ?? "");
    return div.innerHTML;
  };

  const hasValue = (value) => value !== null && value !== undefined && value !== "";

  const setStatus = (text, kind = "", orbState = null) => {
    status.textContent = text || "";
    status.dataset.kind = kind;
    status.classList.toggle("is-visible", Boolean(text));
    status.classList.toggle("is-error", kind === "error");
    setOrbState(orbState || (kind === "error" ? "error" : "idle"));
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
        stale: Boolean(data.stale),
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
        { asOf: data.as_of, stale: Boolean(data.stale) }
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
        stale: Boolean(data.stale),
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
        { asOf: data.as_of, stale: Boolean(data.stale) }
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

  const legacyCopy = (text) => {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    try {
      area.select();
      return document.execCommand("copy");
    } finally {
      area.remove();
    }
  };

  async function copyAnswer(index) {
    const item = state.messages[index];
    if (!item) return;
    try {
      let copied = false;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        try {
          await navigator.clipboard.writeText(item.content);
          copied = true;
        } catch (error) {
          copied = legacyCopy(item.content);
        }
      } else {
        copied = legacyCopy(item.content);
      }
      if (!copied) throw new Error("Copy failed.");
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
      button.addEventListener("click", () => {
        closeDrawers(false);
        openConversation(Number(button.dataset.conversationId));
      });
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

  async function loadPreferences() {
    try {
      const data = await window.BeaconApi.request("/api/companion/preferences");
      if (personalitySelect && data && data.personality) personalitySelect.value = data.personality;
      if (knowledgeSelect && data && data.knowledge_level) knowledgeSelect.value = data.knowledge_level;
      if (proactiveToggle && data) proactiveToggle.checked = Boolean(data.proactive_enabled);
      if (voiceNameSelect && data && data.voice_name) voiceNameSelect.value = data.voice_name;
      if (voiceSpeedInput && data && data.voice_speed) voiceSpeedInput.value = data.voice_speed;
    } catch (error) {
      // Keep the server-rendered defaults when preferences cannot be read.
    }
  }

  async function savePreferences() {
    if (!personalitySelect || !knowledgeSelect) return;
    try {
      await window.BeaconApi.request("/api/companion/preferences", {
        method: "PUT",
        body: {
          personality: personalitySelect.value,
          knowledge_level: knowledgeSelect.value,
          proactive_enabled: proactiveToggle ? proactiveToggle.checked : false,
          voice_enabled: true,
          voice_name: voiceNameSelect ? voiceNameSelect.value : null,
          voice_speed: voiceSpeedInput ? Number(voiceSpeedInput.value) : null,
          voice_muted: false,
        },
      });
    } catch (error) {
      setStatus(error.message || "Could not save preferences.", "error");
    }
  }

  async function loadEvents() {
    try {
      const query = state.lastEventId ? "?after_id=" + encodeURIComponent(state.lastEventId) : "";
      const data = await window.BeaconApi.request("/api/companion/events" + query);
      const events = data && Array.isArray(data.events) ? data.events : [];
      if (!events.length) return;
      const newest = events[0];
      const newestId = Number(newest.id) || 0;
      if (!newestId || newestId <= state.lastEventId) return;
      state.lastEventId = newestId;
      if (state.sending) return;
      const text = newest.title
        ? newest.title + (newest.body ? ": " + newest.body : "")
        : newest.body || "New companion event.";
      setStatus(text, "", "event");
    } catch (error) {
      // Keep the current state when events cannot be read.
    }
  }

  let streamBubble = null;

  function setTyping(visible) {
    if (typingIndicator) typingIndicator.hidden = !visible;
  }

  function beginStreamingMessage(userText) {
    const now = new Date().toISOString();
    state.messages = [
      ...state.messages,
      { role: "user", content: userText, created_at: now, streaming: true },
      { role: "assistant", content: "", created_at: now, streaming: true },
    ];
    renderMessages(state.messages);
    const bubbles = transcript.querySelectorAll(".chat-bubble--assistant");
    streamBubble = bubbles.length ? bubbles[bubbles.length - 1] : null;
    if (streamBubble) {
      streamBubble.dataset.streaming = "true";
      const body = streamBubble.querySelector("p");
      if (body) body.textContent = "";
    }
    setTyping(true);
  }

  function appendStreamingText(text) {
    if (!streamBubble || !text) return;
    setTyping(false);
    const body = streamBubble.querySelector("p");
    if (body) body.textContent += text;
    transcript.scrollTop = transcript.scrollHeight;
  }

  function resetStreamingMessage() {
    if (!streamBubble) return;
    const body = streamBubble.querySelector("p");
    if (body) body.textContent = "";
    setTyping(true);
  }

  function dropStreamingMessages() {
    state.messages = state.messages.filter((item) => !item.streaming);
    streamBubble = null;
    renderMessages(state.messages);
  }

  function handleSseBlock(block, onEvent) {
    let eventName = "message";
    const dataLines = [];
    block.split("\n").forEach((rawLine) => {
      const line = rawLine.replace(/\r$/, "");
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    });
    if (!dataLines.length) return;
    let data;
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch (error) {
      return;
    }
    onEvent(eventName, data || {});
  }

  async function consumeSse(response, onEvent) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let index = buffer.indexOf("\n\n");
        while (index >= 0) {
          const block = buffer.slice(0, index);
          buffer = buffer.slice(index + 2);
          handleSseBlock(block, onEvent);
          index = buffer.indexOf("\n\n");
        }
      }
      buffer += decoder.decode();
      if (buffer.trim()) handleSseBlock(buffer, onEvent);
    } catch (error) {
      try {
        await reader.cancel();
      } catch (cancelError) {
        // The stream is already closed.
      }
      throw error;
    }
  }

  async function ensureCsrfToken() {
    let token = window.BeaconApi && typeof window.BeaconApi.csrfToken === "function" ? window.BeaconApi.csrfToken() : "";
    if (token) return token;
    try {
      const response = await fetch("/api/me/csrf", { credentials: "same-origin" });
      if (!response.ok) return "";
      const data = await response.json();
      token = data && data.csrf_token ? data.csrf_token : "";
      if (token && window.sessionStorage) window.sessionStorage.setItem("beacon.csrfToken", token);
    } catch (error) {
      token = "";
    }
    return token;
  }

  async function sendMessageJson() {
    const message = messageInput.value.trim();
    state.sending = true;
    sendButton.disabled = true;
    sendButton.textContent = "Thinking…";
    setStatus("Beacon AI is reading your data.", "", "thinking");
    try {
      const data = await window.BeaconApi.request("/api/companion/messages", {
        method: "POST",
        idempotencyKey: "companion-" + (state.conversationId || "new"),
        body: {
          message,
          conversation_id: state.conversationId,
          mode: document.getElementById("companion-mode").value,
          personality: personalitySelect ? personalitySelect.value : "mentor",
          knowledge_level: knowledgeSelect ? knowledgeSelect.value : "beginner",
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

  async function sendMessageStream(message) {
    state.sending = true;
    sendButton.disabled = true;
    sendButton.textContent = "Thinking…";
    setStatus("Beacon AI is reading your data.", "", "thinking");
    beginStreamingMessage(message);
    let completed = false;
    try {
      const csrf = await ensureCsrfToken();
      const requestId = window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() : String(Date.now()) + "-" + Math.random().toString(16).slice(2);
      const response = await fetch("/api/companion/messages/stream", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
          "X-Idempotency-Key": "companion-stream-" + requestId,
          "X-Request-Id": requestId,
        },
        body: JSON.stringify({
          message,
          conversation_id: state.conversationId,
          mode: document.getElementById("companion-mode").value,
          personality: personalitySelect ? personalitySelect.value : "mentor",
          knowledge_level: knowledgeSelect ? knowledgeSelect.value : "beginner",
        }),
      });
      if (!response.ok) {
        const type = response.headers.get("content-type") || "";
        const body = type.includes("application/json") ? await response.json() : await response.text();
        const raw = body && typeof body === "object" ? body.detail || body.message || "The request failed." : body;
        const detail = Array.isArray(raw) ? raw.map((item) => (typeof item === "string" ? item : item && item.msg ? item.msg : JSON.stringify(item))).join("; ") : raw;
        const error = new Error(detail || "Request failed (" + response.status + ")");
        error.status = response.status;
        error.payload = body && typeof body === "object" ? body : null;
        throw error;
      }
      if (!response.body || typeof response.body.getReader !== "function") {
        throw new Error("Streaming is not available in this browser.");
      }
      let ended = false;
      await consumeSse(response, (name, data) => {
        if (name === "delta") {
          appendStreamingText(data.text || "");
        } else if (name === "reset") {
          resetStreamingMessage();
        } else if (name === "done") {
          ended = true;
          completed = true;
          state.conversationId = data.conversation_id;
          messageInput.value = "";
          setTyping(false);
          setStatus("", "", "idle");
        } else if (name === "error") {
          const error = new Error(data.detail || "The AI service did not answer. Try again later.");
          error.status = data.status || 503;
          throw error;
        }
      });
      if (!ended) {
        const error = new Error("The AI stream ended early.");
        error.status = 503;
        throw error;
      }
      await openConversation(state.conversationId);
      await loadConversations();
      loadContext();
    } catch (error) {
      setTyping(false);
      if (!completed) dropStreamingMessages();
      const text = error.message || "The companion did not answer.";
      const unavailable = !error.status || error.status === 503;
      await loadConversations();
      if (!state.conversationId) {
        const first = list.querySelector("[data-conversation-id]");
        if (first) await openConversation(Number(first.dataset.conversationId));
      }
      setStatus(unavailable ? "Companion unavailable. " + text : text, "error");
    } finally {
      setTyping(false);
      state.sending = false;
      sendButton.disabled = false;
      sendButton.textContent = "Send";
      streamBubble = null;
    }
  }

  async function sendMessage() {
    const message = messageInput.value.trim();
    if (!message || state.sending) return;
    const canStream =
      typeof window.fetch === "function" &&
      typeof window.TextDecoder === "function" &&
      window.BeaconApi &&
      typeof window.BeaconApi.csrfToken === "function";
    if (!canStream) {
      await sendMessageJson();
      return;
    }
    await sendMessageStream(message);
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
  const courseStatusLabel = (status) => {
    if (status === "completed") return "Completed";
    if (status === "in_progress") return "In progress";
    return "Not started";
  };

  const courseLessonButton = (module) => {
    const lessonId = module.next_lesson_id || (module.lessons[0] && module.lessons[0].id);
    if (!lessonId) return "";
    const label = module.status === "completed" ? "Review" : module.status === "in_progress" ? "Continue" : "Start";
    return (
      '<button class="btn btn--sm" type="button" data-course-lesson="' +
      escapeHtml(lessonId) +
      '" data-course-module="' +
      escapeHtml(module.id) +
      '">' +
      label +
      "</button>"
    );
  };

  const renderCourseLesson = () => {
    if (!state.courseLesson) return "";
    const lesson = state.courseLesson.lesson;
    const module = state.courseLesson.module;
    const quiz = state.courseLesson.quiz || [];
    const result = state.courseResult && state.courseResult.module_id === module.id ? state.courseResult : null;
    const facts = (lesson.facts || []).map((fact) => "<li>" + escapeHtml(fact) + "</li>").join("");
    const explanation = (lesson.explanation || []).map((item) => "<p>" + escapeHtml(item) + "</p>").join("");
    const deeper = lesson.deeper ? '<p class="muted"><strong>Go deeper.</strong> ' + escapeHtml(lesson.deeper) + "</p>" : "";
    const questions = quiz
      .map(
        (question) =>
          '<fieldset><legend>' +
          escapeHtml(question.prompt) +
          '</legend>' +
          question.options
            .map(
              (option) =>
                '<label><input type="radio" name="q-' +
                escapeHtml(question.id) +
                '" value="' +
                escapeHtml(option.key) +
                '"> ' +
                escapeHtml(option.text) +
                "</label>"
            )
            .join("") +
          "</fieldset>"
      )
      .join("");
    const feedback = (result && result.results ? result.results : [])
      .map((item) => {
        const question = quiz.find((entry) => entry.id === item.question_id);
        const prompt = question ? question.prompt : item.question_id;
        return (
          '<li class="' +
          (item.correct ? "quiz-feedback--correct" : "quiz-feedback--wrong") +
          '"><strong>' +
          (item.correct ? "Correct" : "Review") +
          ": " +
          escapeHtml(prompt) +
          "</strong><span class=" +
          '"muted">' +
          escapeHtml(item.explanation || "") +
          "</span></li>"
        );
      })
      .join("");
    const resultHtml = result
      ? '<div class="result-panel is-visible ' +
        (result.passed ? "is-success" : "is-error") +
        '"><strong>' +
        (result.passed ? "Module completed." : "Not passed yet.") +
        "</strong> Score: " +
        escapeHtml(String(result.score)) +
        "% (" +
        escapeHtml(String(result.correct || 0)) +
        "/" +
        escapeHtml(String(result.total || quiz.length)) +
        "). " +
        (result.passed
          ? "The best score is saved. You can retake the quiz at any time."
          : "The pass mark is 70%. Review the lesson and try again.") +
        (feedback ? '<ul class="quiz-feedback">' + feedback + "</ul>" : "") +
        "</div>"
      : "";
    return (
      '<article class="companion-course-lesson" aria-labelledby="companion-course-lesson-title">' +
      '<h3 id="companion-course-lesson-title">' +
      escapeHtml(lesson.title) +
      "</h3>" +
      '<p class="muted"><strong>' +
      escapeHtml(module.title) +
      "</strong> · " +
      escapeHtml(lesson.level) +
      "</p>" +
      '<p class="result-panel is-visible is-warning"><strong>Risk warning.</strong> ' +
      escapeHtml(lesson.risk_warning) +
      "</p>" +
      '<p><strong>Goal.</strong> ' +
      escapeHtml(lesson.goal) +
      "</p>" +
      "<ul>" +
      facts +
      "</ul>" +
      explanation +
      deeper +
      '<p><strong>Hypothetical example.</strong> ' +
      escapeHtml(String(lesson.example || "").replace(/^Hypothetical example:\s*/i, "")) +
      "</p>" +
      '<p><strong>Next step.</strong> ' +
      escapeHtml(lesson.next_step) +
      "</p>" +
      '<form class="companion-course-quiz" data-course-quiz="' +
      escapeHtml(module.id) +
      '"><h4>Module quiz</h4>' +
      questions +
      '<div class="button-row"><button class="btn btn--primary btn--sm" type="button" data-course-submit="true">Submit quiz</button>' +
      '<button class="btn btn--sm btn--ghost" type="button" data-course-next-lesson="' +
      escapeHtml(module.id) +
      '">Next lesson</button></div></form>' +
      resultHtml +
      "</article>"
    );
  };

  const renderCourse = () => {
    if (!courseBody) return;
    if (!state.course) {
      courseBody.innerHTML = '<p class="muted">Course is not available.</p>';
      return;
    }
    const modules = state.course.modules || [];
    const total = state.course.total_modules || modules.length;
    const completed = state.course.completed_modules || 0;
    const percent = total ? Math.round((completed / total) * 100) : 0;
    const ring = document.getElementById("companion-course-ring");
    const ringValue = document.getElementById("companion-course-ring-value");
    if (ring) {
      ring.style.setProperty("--bento-value", String(percent));
      ring.setAttribute("aria-label", "Course progress " + percent + " percent");
    }
    if (ringValue) ringValue.textContent = percent + "%";
    const started = (state.course.progress || []).length > 0;
    const intro = started
      ? '<p class="muted">' +
        completed +
        " of " +
        total +
        " modules complete. The pass mark is " +
        escapeHtml(String(state.course.pass_percent || 70)) +
        "%.</p>"
      : '<p>Learn forex step by step. The first module is free to review. Quizzes are graded on the server.</p>' +
        '<div class="button-row"><button class="btn btn--primary" type="button" data-course-start="true">Teach me forex step by step</button></div>';
    const rows = modules
      .map((module) => {
        const score = module.best_score || 0;
        const barWidth = module.status === "completed" ? 100 : Math.max(0, Math.min(100, score));
        return (
          '<div class="companion-course-module"><div class="companion-course-module__head"><strong>' +
          escapeHtml(module.order + ". " + module.title) +
          '</strong><span class="badge badge--info">' +
          escapeHtml(courseStatusLabel(module.status)) +
          "</span></div>" +
          '<div class="companion-course-progress"><span style="width:' +
          barWidth +
          '%"></span></div>' +
          '<p class="muted">' +
          module.lessons.length +
          " lessons · best score " +
          escapeHtml(String(score)) +
          "%</p>" +
          courseLessonButton(module) +
          "</div>"
        );
      })
      .join("");
    courseBody.innerHTML =
      '<div class="companion-course-progress"><span style="width:' +
      percent +
      '%"></span></div>' +
      intro +
      rows +
      '<p class="muted">More modules are coming next.</p>' +
      renderCourseLesson();
  };

  async function loadCourse() {
    if (!coursePanel) return;
    try {
      const response = await fetch("/api/companion/course", { credentials: "same-origin" });
      if (!response.ok) throw new Error("Course is not available.");
      state.course = await response.json();
      renderCourse();
    } catch (error) {
      state.course = null;
      renderCourse();
    }
  }

  async function openCourseLesson(moduleId, lessonId) {
    try {
      await window.BeaconApi.request("/api/companion/course/progress", {
        method: "POST",
        body: { module_id: moduleId, lesson_id: lessonId },
      });
    } catch (error) {
      setStatus(error.message || "Could not save course progress.", "error");
    }
    try {
      const response = await fetch("/api/companion/course/lessons/" + encodeURIComponent(lessonId), {
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("Lesson is not available.");
      state.courseLesson = await response.json();
      state.courseResult = null;
      await loadCourse();
      if (coursePanel) coursePanel.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      setStatus(error.message || "Lesson is not available.", "error");
    }
  }

  async function openNextCourseLesson(moduleId) {
    if (!state.course) return;
    const modules = state.course.modules || [];
    const index = modules.findIndex((item) => item.id === moduleId);
    if (index < 0) return;
    const current = state.courseLesson && state.courseLesson.lesson ? state.courseLesson.lesson.lesson_id : null;
    const module = modules[index];
    const lessonIndex = module.lessons.findIndex((item) => item.id === current);
    const next = module.lessons[lessonIndex + 1];
    if (next) {
      await openCourseLesson(module.id, next.id);
      return;
    }
    const nextModule = modules[index + 1];
    if (nextModule && nextModule.lessons[0]) {
      await openCourseLesson(nextModule.id, nextModule.lessons[0].id);
    }
  }

  async function submitCourseQuiz(form) {
    const moduleId = form.dataset.courseQuiz;
    const chosen = Array.from(form.querySelectorAll("input[type='radio']:checked"));
    if (chosen.length !== 2) {
      setStatus("Answer both quiz questions before you submit.", "error");
      return;
    }
    const answers = chosen.map((input) => ({
      question_id: input.name.replace(/^q-/, ""),
      chosen: input.value,
    }));
    try {
      const data = await window.BeaconApi.request(
        "/api/companion/course/modules/" + encodeURIComponent(moduleId) + "/quiz",
        { method: "POST", body: { answers } }
      );
      state.courseResult = data;
      await loadCourse();
      setStatus(data.passed ? "Module completed." : "Quiz not passed. Try again when ready.", data.passed ? "" : "error");
    } catch (error) {
      setStatus(error.message || "Could not submit the quiz.", "error");
    }
  }

  const syncCourseVisibility = () => {
    if (!coursePanel) return;
    const mode = document.getElementById("companion-mode");
    const show = mode && mode.value === "education";
    coursePanel.hidden = !show;
    if (show && !state.course) loadCourse();
  };

  if (courseBody) {
    courseBody.addEventListener("click", (event) => {
      const start = event.target.closest("[data-course-start]");
      if (start && state.course && state.course.modules[0] && state.course.modules[0].lessons[0]) {
        const first = state.course.modules[0];
        openCourseLesson(first.id, first.lessons[0].id);
        return;
      }
      const lesson = event.target.closest("[data-course-lesson]");
      if (lesson) {
        openCourseLesson(lesson.dataset.courseModule, lesson.dataset.courseLesson);
        return;
      }
      const submit = event.target.closest("[data-course-submit]");
      if (submit) {
        const form = submit.closest("[data-course-quiz]");
        if (form) submitCourseQuiz(form);
        return;
      }
      const next = event.target.closest("[data-course-next-lesson]");
      if (next) openNextCourseLesson(next.dataset.courseNextLesson);
    });
    courseBody.addEventListener("submit", (event) => {
      const form = event.target.closest("[data-course-quiz]");
      if (!form) return;
      event.preventDefault();
      submitCourseQuiz(form);
    });
  }

  const modeSelect = document.getElementById("companion-mode");
  if (modeSelect) modeSelect.addEventListener("change", syncCourseVisibility);
  syncCourseVisibility();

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
  if (personalitySelect) personalitySelect.addEventListener("change", savePreferences);
  if (knowledgeSelect) knowledgeSelect.addEventListener("change", savePreferences);
  if (proactiveToggle) proactiveToggle.addEventListener("change", savePreferences);
  window.addEventListener("focus", loadEvents);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) loadEvents();
  });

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

  if (orbCanvas) {
    if (window.BeaconCompanionOrb && typeof window.BeaconCompanionOrb.create === "function") {
      orb = window.BeaconCompanionOrb.create(orbCanvas);
    }
    if (!orb) orbCanvas.hidden = true;
  }
  setOrbState(app && app.dataset.companionAvailable === "false" ? "error" : "idle");

  const voiceAvailable = app && app.dataset.companionVoiceAvailable === "true";
  const voiceRecordButton = document.getElementById("companion-voice-record");
  const voiceStopButton = document.getElementById("companion-voice-stop");
  const voiceInterruptButton = document.getElementById("companion-voice-interrupt");
  const voiceNameSelect = document.getElementById("companion-voice-name");
  const voiceSpeedInput = document.getElementById("companion-voice-speed");
  const voiceStatus = document.getElementById("companion-voice-status");

  let mediaRecorder = null;
  let recordedChunks = [];
  let recordingStream = null;
  let audioContext = null;
  let currentAudio = null;

  const setVoiceStatus = (text) => {
    if (voiceStatus) voiceStatus.textContent = text || "";
  };

  async function startRecording() {
    if (!voiceAvailable || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setVoiceStatus("Voice is not available in this browser.");
      return;
    }
    try {
      recordingStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recordedChunks = [];
      mediaRecorder = new MediaRecorder(recordingStream);
      mediaRecorder.addEventListener("dataavailable", (event) => {
        if (event.data && event.data.size) recordedChunks.push(event.data);
      });
      mediaRecorder.addEventListener("stop", sendRecordedAudio);
      mediaRecorder.start();
      setOrbState("listening");
      setVoiceStatus("Listening…");
      if (voiceRecordButton) voiceRecordButton.textContent = "Release to send";
    } catch (error) {
      setVoiceStatus("Microphone access was not granted.");
      setOrbState("idle");
    }
  }

  function stopRecording() {
    if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
    if (recordingStream) {
      recordingStream.getTracks().forEach((track) => track.stop());
      recordingStream = null;
    }
    if (voiceRecordButton) voiceRecordButton.textContent = "Hold to talk";
  }

  async function sendRecordedAudio() {
    if (!recordedChunks.length) {
      setVoiceStatus("No speech was recorded.");
      setOrbState("idle");
      return;
    }
    const blob = new Blob(recordedChunks, { type: recordedChunks[0].type || "audio/webm" });
    recordedChunks = [];
    const csrf = await ensureCsrfToken();
    const form = new FormData();
    form.append("audio", blob, "voice.webm");
    form.append("duration_ms", "500");
    form.append("mode", document.getElementById("companion-mode").value);
    form.append("personality", personalitySelect ? personalitySelect.value : "mentor");
    if (knowledgeSelect) form.append("knowledge_level", knowledgeSelect.value);
    if (voiceNameSelect) form.append("voice_name", voiceNameSelect.value);
    if (voiceSpeedInput) form.append("speed", voiceSpeedInput.value);
    if (state.conversationId) form.append("conversation_id", String(state.conversationId));
    setOrbState("thinking");
    setTyping(true);
    try {
      const response = await fetch("/api/companion/voice/ask", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRF-Token": csrf },
        body: form,
      });
      if (!response.ok) throw new Error("Voice request failed.");
      const data = await response.json();
      state.conversationId = data.conversation_id || state.conversationId;
      if (data.transcript) {
        messageInput.value = data.transcript;
      }
      if (data.answer) {
        transcript.innerHTML += '<div class="chat-bubble chat-bubble--assistant"><div class="chat-bubble__head"><span class="chat-role">Beacon AI</span></div><p>' + escapeHtml(data.answer) + '</p></div>';
      }
      await openConversation(state.conversationId);
      await loadConversations();
      loadContext();
      if (data.audio_base64) {
        const binary = atob(data.audio_base64);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
        const audioBlob = new Blob([bytes], { type: data.audio_mime || "audio/mpeg" });
        const url = URL.createObjectURL(audioBlob);
        if (currentAudio) currentAudio.pause();
        currentAudio = new Audio(url);
        currentAudio.addEventListener("ended", () => {
          setOrbState("idle");
          URL.revokeObjectURL(url);
        });
        setOrbState("speaking");
        await currentAudio.play();
      } else {
        setOrbState("idle");
      }
      if (data.speech_error) setVoiceStatus(data.speech_error);
      else setVoiceStatus("Done.");
    } catch (error) {
      setVoiceStatus(error.message || "Voice failed.");
      setOrbState("error");
    } finally {
      setTyping(false);
    }
  }

  if (voiceRecordButton) {
    voiceRecordButton.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      startRecording();
    });
    voiceRecordButton.addEventListener("pointerup", stopRecording);
    voiceRecordButton.addEventListener("pointerleave", stopRecording);
  }
  if (voiceStopButton) {
    voiceStopButton.addEventListener("click", () => {
      stopRecording();
      if (currentAudio) currentAudio.pause();
      setOrbState("idle");
      setVoiceStatus("Stopped.");
    });
  }
  if (voiceInterruptButton) {
    voiceInterruptButton.addEventListener("click", () => {
      if (currentAudio) currentAudio.pause();
      setOrbState("idle");
      setVoiceStatus("Interrupted.");
    });
  }
  if (voiceNameSelect) {
    voiceNameSelect.addEventListener("change", savePreferences);
  }
  if (voiceSpeedInput) {
    voiceSpeedInput.addEventListener("change", savePreferences);
  }


  // Deep link from a signal card: prefill the question and focus the input.
  const params = new URLSearchParams(window.location.search);
  const prefill = (params.get("ask") || params.get("message") || "").trim();
  if (prefill && messageInput) {
    messageInput.value = prefill;
    messageInput.focus();
  }

  const loadRecap = () => {
    const root = document.getElementById("companion-recap-body");
    if (!root) return;
    fetch("/api/companion/recap", { credentials: "same-origin" })
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        root.replaceChildren();
        const p = document.createElement("p");
        p.textContent = data && data.summary ? data.summary : "Weekly recap is not available.";
        root.appendChild(p);
      })
      .catch(() => {
        root.replaceChildren();
        const p = document.createElement("p");
        p.textContent = "Weekly recap is not available.";
        root.appendChild(p);
      });
  };

  loadPreferences();
  loadConversations();
  loadContext();
  loadEvents();
  loadRecap();
})();
