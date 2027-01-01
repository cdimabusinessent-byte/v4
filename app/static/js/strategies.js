(() => {
  "use strict";
  const result = document.querySelector("#strategy-configs-result");
  const form = document.querySelector("#paper-config-form");
  const nameInput = document.querySelector("#paper-config-name");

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

  // --- User live strategies (paid plans only) ----------------------------
  const liveResult = document.querySelector("#live-configs-result");
  const liveForm = document.querySelector("#live-config-form");
  const liveNameInput = document.querySelector("#live-config-name");
  const livePanel = document.querySelector("#live-activate-panel");
  const liveProfileSelect = document.querySelector("#live-activate-profile");
  const liveConfirmInput = document.querySelector("#live-activate-confirm");
  const liveSubmit = document.querySelector("#live-activate-submit");
  let pendingLiveId = null;

  const sayLive = (text, isError) => {
    if (!liveResult) return;
    liveResult.textContent = text;
    liveResult.classList.add("is-visible");
    liveResult.classList.toggle("is-error", Boolean(isError));
  };

  const reloadAfterLiveMessage = () => {
    liveResult?.scrollIntoView({ block: "center" });
    window.setTimeout(() => window.location.reload(), 3000);
  };

  async function liveRequest(path, method, body) {
    try {
      const answer = await request(path, {
        method,
        body: body ? JSON.stringify(body) : undefined,
      });
      if (answer && answer.message) {
        sayLive(answer.message);
      } else {
        sayLive(method === "DELETE" ? "Deleted." : "Done.");
      }
      reloadAfterLiveMessage();
      return answer;
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(liveResult, error)) return null;
      sayLive(error.message || "The request failed.", true);
      return null;
    }
  }

  const resetLiveForm = () => {
    if (!liveForm) return;
    delete liveForm.dataset.editingId;
    if (liveNameInput) liveNameInput.value = "";
    liveForm.querySelectorAll('input[name="live-strategy"]').forEach((input) => {
      input.checked = false;
    });
    const heading = liveForm.querySelector("[data-live-form-heading]");
    if (heading) heading.textContent = "Add a live strategy";
  };

  if (liveForm) {
    liveForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const name = (liveNameInput && liveNameInput.value || "").trim();
      const picked = liveForm.querySelector('input[name="live-strategy"]:checked');
      if (!name) {
        sayLive("Give this live strategy a name first.", true);
        liveNameInput && liveNameInput.focus();
        return;
      }
      if (!picked) {
        sayLive("Pick one strategy. A live config holds exactly one strategy.", true);
        return;
      }
      const editingId = liveForm.dataset.editingId;
      if (editingId) {
        void liveRequest(`/api/strategy-configs/live/${editingId}`, "PATCH", {
          name,
          strategy_names: [picked.value],
        });
      } else {
        void liveRequest("/api/strategy-configs/live", "POST", {
          name,
          strategy_names: [picked.value],
        });
      }
    });
  }

  const closeLivePanel = () => {
    pendingLiveId = null;
    if (livePanel) livePanel.hidden = true;
    if (liveConfirmInput) liveConfirmInput.value = "";
  };

  document.querySelectorAll("[data-live-activate]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!livePanel) return;
      pendingLiveId = button.dataset.liveActivate;
      const card = button.closest("[data-live-card]");
      const name = card ? card.getAttribute("data-live-name") : "";
      const label = card ? card.getAttribute("data-live-label") : "";
      const profileId = card ? card.getAttribute("data-live-profile-id") : "";
      const title = livePanel.querySelector("[data-live-activate-name]");
      if (title) title.textContent = name || "This live strategy";
      const warn = livePanel.querySelector("[data-live-activate-label]");
      if (warn) warn.textContent = label || "";
      if (liveProfileSelect) liveProfileSelect.value = profileId || "";
      if (liveConfirmInput) liveConfirmInput.value = "";
      livePanel.hidden = false;
      livePanel.scrollIntoView({ block: "center" });
      liveConfirmInput && liveConfirmInput.focus();
    });
  });

  const livePanelCancel = document.querySelector("[data-live-activate-cancel]");
  if (livePanelCancel) livePanelCancel.addEventListener("click", closeLivePanel);

  if (liveSubmit) {
    liveSubmit.addEventListener("click", () => {
      if (!pendingLiveId) return;
      const profileId = liveProfileSelect ? liveProfileSelect.value : "";
      const typed = liveConfirmInput ? liveConfirmInput.value.trim() : "";
      if (!profileId) {
        sayLive("Choose an MT5 profile first.", true);
        liveProfileSelect && liveProfileSelect.focus();
        return;
      }
      if (typed !== "ACTIVATE") {
        sayLive("Type ACTIVATE exactly to confirm this live activation.", true);
        liveConfirmInput && liveConfirmInput.focus();
        return;
      }
      const id = pendingLiveId;
      liveSubmit.disabled = true;
      void liveRequest(`/api/strategy-configs/live/${id}/activate`, "POST", {
        profile_id: Number(profileId),
      }).then((answer) => {
        liveSubmit.disabled = false;
        if (answer) closeLivePanel();
      });
    });
  }

  document.querySelectorAll("[data-live-deactivate]").forEach((button) => {
    button.addEventListener("click", () => {
      void liveRequest(`/api/strategy-configs/live/${button.dataset.liveDeactivate}/deactivate`, "POST");
    });
  });

  document.querySelectorAll("[data-live-delete]").forEach((button) => {
    button.addEventListener("click", () => {
      void liveRequest(`/api/strategy-configs/live/${button.dataset.liveDelete}`, "DELETE");
    });
  });

  document.querySelectorAll("[data-live-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!liveForm) return;
      liveForm.dataset.editingId = button.dataset.liveEdit;
      const card = button.closest("[data-live-card]");
      const name = card ? card.querySelector("[data-live-name]")?.textContent.trim() : "";
      if (liveNameInput) liveNameInput.value = name || "";
      const strategy = card ? card.getAttribute("data-live-strategy") : "";
      liveForm.querySelectorAll('input[name="live-strategy"]').forEach((input) => {
        input.checked = input.value === strategy;
      });
      const heading = liveForm.querySelector("[data-live-form-heading]");
      if (heading) heading.textContent = "Edit this live strategy";
      liveForm.scrollIntoView({ block: "center" });
      liveNameInput && liveNameInput.focus();
    });
  });

  const liveCancel = document.querySelector("[data-live-cancel]");
  if (liveCancel) liveCancel.addEventListener("click", resetLiveForm);

  // --- Strategy table sort and side drawer -------------------------------
  const strategyTable = document.getElementById("strategy-table");
  if (strategyTable) {
    const tbody = strategyTable.querySelector("tbody");
    const sortButtons = [...strategyTable.querySelectorAll("th [data-sort-column]")];
    let sortState = { column: null, direction: 1 };
    const cellValue = (row, column, type) => {
      const cell = row.children[column];
      if (!cell) return null;
      const raw = cell.textContent.trim();
      if (type === "number") {
        const match = raw.replace(/,/g, "").match(/-?\d+(\.\d+)?/);
        return match ? Number(match[0]) : null;
      }
      return raw.toLowerCase();
    };
    const sortRows = (column, type, direction) => {
      const rows = [...tbody.querySelectorAll("tr")].filter((row) => row.querySelector("td:not([colspan])"));
      rows.sort((a, b) => {
        const left = cellValue(a, column, type);
        const right = cellValue(b, column, type);
        if (left === null && right === null) return 0;
        if (left === null) return 1;
        if (right === null) return -1;
        if (left < right) return -1 * direction;
        if (left > right) return 1 * direction;
        return 0;
      });
      rows.forEach((row) => tbody.appendChild(row));
    };
    sortButtons.forEach((button) => {
      button.addEventListener("click", () => {
        const column = Number(button.dataset.sortColumn);
        const type = button.dataset.sortType || "text";
        const direction = sortState.column === column ? -sortState.direction : (type === "number" ? -1 : 1);
        sortState = { column, direction };
        sortButtons.forEach((other) => {
          const th = other.closest("th");
          if (th) th.removeAttribute("aria-sort");
        });
        const th = button.closest("th");
        if (th) th.setAttribute("aria-sort", direction === 1 ? "ascending" : "descending");
        sortRows(column, type, direction);
        if (window.BeaconTables && window.BeaconTables.refresh) window.BeaconTables.refresh();
      });
    });

    const drawer = document.getElementById("strategy-drawer");
    const drawerBody = document.getElementById("strategy-drawer-body");
    const drawerTitle = document.getElementById("strategy-drawer-title");
    let strategies = [];
    try {
      const data = document.getElementById("beacon-strategy-data");
      strategies = data && data.textContent ? JSON.parse(data.textContent) : [];
    } catch (error) {
      strategies = [];
    }
    let lastFocus = null;
    const closeDrawer = () => {
      if (!drawer) return;
      drawer.hidden = true;
      if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
    };
    const fact = (label, value) => {
      const wrap = document.createElement("div");
      wrap.className = "side-drawer__fact";
      const name = document.createElement("span");
      name.textContent = label;
      const text = document.createElement("strong");
      text.textContent = value === null || value === undefined || value === "" ? "—" : String(value);
      wrap.append(name, text);
      return wrap;
    };
    const openDrawer = (id, trigger) => {
      const item = strategies.find((entry) => entry.strategy_id === id);
      if (!item || !drawer || !drawerBody) return;
      const score = item.latest_scorecard || {};
      lastFocus = trigger || null;
      if (drawerTitle) drawerTitle.textContent = item.display_name || id;
      drawerBody.replaceChildren();
      if (item.hypothesis) {
        const text = document.createElement("p");
        text.textContent = item.hypothesis;
        drawerBody.append(text);
      }
      const facts = document.createElement("div");
      facts.className = "side-drawer__facts";
      facts.append(
        fact("Lifecycle", String(item.lifecycle_stage || "").replace(/_/g, " ")),
        fact("Signals", item.enabled_for_signals ? "Enabled" : "Disabled"),
        fact("Evidence", score.evaluation_stage || (score.status ? String(score.status).replace(/_/g, " ") : "—")),
        fact("Sample", score.sample_size),
        fact("Expectancy", score.expectancy),
        fact("Drawdown", score.max_drawdown_pct === undefined || score.max_drawdown_pct === null ? "—" : `${score.max_drawdown_pct}%`),
        fact("Portfolio impact", score.improves_portfolio === undefined || score.improves_portfolio === null ? "Not evaluated" : (score.improves_portfolio ? "Improves" : "Harms")),
        fact("Timeframes", (item.supported_timeframes || []).join(", ") || "Not declared")
      );
      drawerBody.append(facts);
      if (Array.isArray(item.suitable_regimes) && item.suitable_regimes.length) {
        const regimes = document.createElement("p");
        regimes.textContent = `Market conditions: ${item.suitable_regimes.join(", ")}.`;
        drawerBody.append(regimes);
      }
      if (item.status_reason) {
        const reason = document.createElement("p");
        reason.textContent = item.status_reason;
        drawerBody.append(reason);
      }
      const link = document.createElement("a");
      link.className = "btn btn--primary btn--sm";
      link.href = `/ui/strategies/${encodeURIComponent(id)}`;
      link.textContent = "Open full page";
      drawerBody.append(link);
      drawer.hidden = false;
      const closeButton = drawer.querySelector("[data-drawer-close]");
      if (closeButton) closeButton.focus();
    };
    document.querySelectorAll("[data-strategy-open]").forEach((button) => {
      button.addEventListener("click", () => openDrawer(button.dataset.strategyOpen, button));
    });
    if (drawer) {
      drawer.querySelectorAll("[data-drawer-close]").forEach((node) => node.addEventListener("click", closeDrawer));
      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !drawer.hidden) closeDrawer();
      });
      // Keep keyboard focus inside the open drawer.
      drawer.addEventListener("keydown", (event) => {
        if (event.key !== "Tab") return;
        const focusable = [...drawer.querySelectorAll("a, button, [tabindex]:not([tabindex='-1'])")]
          .filter((node) => node.offsetParent !== null);
        if (!focusable.length) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      });
    }
  }

  const draftForm = document.querySelector("#strategy-draft-form");
  const draftText = document.querySelector("#strategy-draft-text");
  const draftSave = document.querySelector("#strategy-draft-save");
  const draftStatus = document.querySelector("#strategy-draft-status");
  let currentDraft = null;
  if (draftForm && draftText && draftStatus) {
    draftForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      currentDraft = null;
      if (draftSave) draftSave.hidden = true;
      draftStatus.textContent = "Checking draft…";
      try {
        const answer = await request("/api/strategy-configs/draft", {
          method: "POST",
          body: JSON.stringify({ text: draftText.value }),
        });
        currentDraft = answer;
        draftStatus.textContent = `${answer.name}: ${answer.strategy_names.join(", ")}. ${answer.notice}`;
        if (draftSave) draftSave.hidden = false;
      } catch (error) {
        draftStatus.textContent = error.message || "Could not draft a strategy.";
      }
    });
    if (draftSave) {
      draftSave.addEventListener("click", async () => {
        if (!currentDraft) return;
        draftSave.disabled = true;
        try {
          const answer = await request("/api/strategy-configs", {
            method: "POST",
            body: JSON.stringify({
              name: currentDraft.name,
              strategy_names: currentDraft.strategy_names,
              parameters: currentDraft.parameters,
              active: false,
            }),
          });
          draftStatus.textContent = answer.message || "Saved as a paper strategy.";
          draftSave.hidden = true;
        } catch (error) {
          draftStatus.textContent = error.message || "Could not save the draft.";
        } finally {
          draftSave.disabled = false;
        }
      });
    }
  }

})();
