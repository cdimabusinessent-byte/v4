(() => {
  const form = document.getElementById("companion-form");
  if (!form) return;

  const state = { conversationId: null, sending: false };
  const transcript = document.getElementById("companion-transcript");
  const list = document.getElementById("companion-conversations");
  const status = document.getElementById("companion-status");
  const sendButton = document.getElementById("companion-send");
  const messageInput = document.getElementById("companion-message");

  const escapeHtml = (value) => {
    const div = document.createElement("div");
    div.textContent = String(value ?? "");
    return div.innerHTML;
  };

  const setStatus = (text, kind = "") => {
    status.textContent = text || "";
    status.dataset.kind = kind;
    status.classList.toggle("is-visible", Boolean(text));
    status.classList.toggle("is-error", kind === "error");
  };

  const timeLabel = (value) => (value ? String(value).slice(0, 16).replace("T", " ") : "");

  function renderMessages(messages) {
    if (!messages.length) {
      transcript.innerHTML = '<p class="muted">No messages yet. Ask a question to start.</p>';
      return;
    }
    transcript.innerHTML = messages
      .map((item) => {
        const role = item.role === "user" ? "user" : "assistant";
        const who = role === "user" ? "You" : "Beacon AI";
        return (
          '<div class="chat-bubble chat-bubble--' + role + '">' +
          '<span class="chat-role">' + who + "</span>" +
          "<p>" + escapeHtml(item.content) + "</p>" +
          '<time datetime="' + escapeHtml(item.created_at || "") + '">' + escapeHtml(timeLabel(item.created_at)) + "</time>" +
          "</div>"
        );
      })
      .join("");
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

  async function loadConversations() {
    try {
      const data = await window.BeaconApi.request("/api/companion/conversations");
      const conversations = data.conversations || [];
      if (!conversations.length) {
        list.textContent = "No conversations yet.";
        return;
      }
      list.innerHTML = conversations
        .map((item) =>
          '<button class="btn btn--sm companion-thread' + (item.id === state.conversationId ? " is-active" : "") + '"' +
          ' type="button" data-conversation-id="' + item.id + '">' +
          escapeHtml(item.title || "Conversation") +
          "</button>"
        )
        .join("");
      list.querySelectorAll("[data-conversation-id]").forEach((button) => {
        button.addEventListener("click", () => openConversation(Number(button.dataset.conversationId)));
      });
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
    } catch (error) {
      const text = error.message || "The companion did not answer.";
      await loadConversations();
      if (!state.conversationId) {
        const first = list.querySelector("[data-conversation-id]");
        if (first) await openConversation(Number(first.dataset.conversationId));
      }
      setStatus(text, "error");
    } finally {
      state.sending = false;
      sendButton.disabled = false;
      sendButton.textContent = "Send";
    }
  }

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

  const newButton = document.getElementById("companion-new");
  if (newButton) {
    newButton.addEventListener("click", () => {
      state.conversationId = null;
      setStatus("");
      transcript.innerHTML = '<p class="muted">No messages yet. Ask a question to start.</p>';
      messageInput.focus();
      loadConversations();
    });
  }

  loadConversations();
})();
