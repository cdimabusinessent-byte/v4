(() => {
  "use strict";
  const result = document.querySelector("#strategy-configs-result");
  const form = document.querySelector("#paper-config-form");
  const nameInput = document.querySelector("#paper-config-name");
  const listEl = document.querySelector("#paper-config-list");
  const trackHost = document.querySelector("#paper-track");

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
  };

  // Show the success line for a few seconds before the reload. A quick
  // reload hides it, so the user never reads what happened.
  const reloadAfterMessage = () => {
    result?.scrollIntoView({ block: "center" });
    window.setTimeout(() => window.location.reload(), 3000);
  };

  const request = (path, options) => window.BeaconApi.request(path, options);

  async function post(path, body) {
    try {
      const answer = await request(path, {
        method: "POST",
        body: body ? JSON.stringify(body) : undefined,
      });
      if (answer && answer.message) {
        say(answer.message);
      } else {
        say("Done.");
      }
      reloadAfterMessage();
      return answer;
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return null;
      say(error.message || "The request failed.", true);
      return null;
    }
  }

  async function patch(path, body) {
    try {
      const answer = await request(path, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      say("Saved.");
      reloadAfterMessage();
      return answer;
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return null;
      say(error.message || "The request failed.", true);
      return null;
    }
  }

  async function remove(path) {
    try {
      await request(path, { method: "DELETE" });
      say("Deleted.");
      reloadAfterMessage();
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return;
      say(error.message || "The request failed.", true);
    }
  }

  if (form) {
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const name = (nameInput && nameInput.value || "").trim();
      const picked = form.querySelector('input[name="paper-strategy"]:checked');
      if (!name) {
        say("Give this paper strategy a name first.", true);
        nameInput && nameInput.focus();
        return;
      }
      if (!picked) {
        say("Pick one strategy. A paper config holds exactly one strategy.", true);
        return;
      }
      const editingId = form.dataset.editingId;
      if (editingId) {
        void patch(`/api/strategy-configs/${editingId}`, {
          name,
          strategy_names: [picked.value],
        });
      } else {
        void post("/api/strategy-configs", {
          name,
          strategy_names: [picked.value],
          active: true,
        });
      }
    });
  }

  const resetForm = () => {
    if (!form) return;
    delete form.dataset.editingId;
    if (nameInput) nameInput.value = "";
    form.querySelectorAll('input[name="paper-strategy"]').forEach((input) => {
      input.checked = false;
    });
    const heading = form.querySelector("[data-form-heading]");
    if (heading) heading.textContent = "Add a paper strategy";
  };

  document.querySelectorAll("[data-paper-activate]").forEach((button) => {
    button.addEventListener("click", () => {
      void post(`/api/strategy-configs/${button.dataset.paperActivate}/activate`, {});
    });
  });

  document.querySelectorAll("[data-paper-deactivate]").forEach((button) => {
    button.addEventListener("click", () => {
      void post(`/api/strategy-configs/${button.dataset.paperDeactivate}/deactivate`, {});
    });
  });

  document.querySelectorAll("[data-paper-delete]").forEach((button) => {
    button.addEventListener("click", () => {
      void remove(`/api/strategy-configs/${button.dataset.paperDelete}`);
    });
  });

  document.querySelectorAll("[data-paper-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!form) return;
      form.dataset.editingId = button.dataset.paperEdit;
      const card = button.closest("[data-paper-card]");
      const name = card ? card.querySelector("[data-paper-name]")?.textContent.trim() : "";
      if (nameInput) nameInput.value = name || "";
      const strategy = card ? card.getAttribute("data-paper-strategy") : "";
      form.querySelectorAll('input[name="paper-strategy"]').forEach((input) => {
        input.checked = input.value === strategy;
      });
      const heading = form.querySelector("[data-form-heading]");
      if (heading) heading.textContent = "Edit this paper strategy";
      form.scrollIntoView({ block: "center" });
      nameInput && nameInput.focus();
    });
  });

  const cancel = document.querySelector("[data-paper-cancel]");
  if (cancel && form) {
    cancel.addEventListener("click", () => resetForm());
  }

  if (listEl && trackHost) {
    const active = listEl.querySelector("[data-paper-active='true']");
    const inactive = listEl.querySelectorAll("[data-paper-active='false']");
    if (active && inactive.length) {
      // The server markup already marks the active row; this only keeps
      // the message line in sync after a page load.
      say(`${active.querySelector("[data-paper-name]")?.textContent.trim() || "Paper strategy"} paper is now active.`);
    }
  }
})();
