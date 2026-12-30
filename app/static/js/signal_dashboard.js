/* Signal dashboard: change the pair and queue a "Remind me" push notification. */
(() => {
  "use strict";

  const form = document.querySelector("#signal-pair-form");
  const select = document.querySelector("#signal-pair");
  const timeframeSelect = document.querySelector("#signal-timeframe");
  const remind = document.querySelector("[data-signal-remind]");
  const result = document.querySelector("#signal-result");

  const fvgCheck = document.querySelector("#fvg-check");
  const fvgToggle = document.querySelector("#fvg-toggle");
  const fvgStatus = document.querySelector("#fvg-status");
  const fvgResult = document.querySelector("#fvg-result");

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
    result.scrollIntoView({ block: "center" });
  };

  const fvgSay = (text, isError) => {
    if (!fvgResult) return;
    fvgResult.textContent = text;
    fvgResult.classList.add("is-visible");
    fvgResult.classList.toggle("is-error", Boolean(isError));
  };

  const setFvgToggleLabel = (enabled) => {
    if (!fvgToggle) return;
    fvgToggle.textContent = "FVG execution: " + (enabled ? "On" : "Off");
    fvgToggle.dataset.enabled = enabled ? "1" : "0";
  };

  if (form && select) {
    select.addEventListener("change", () => form.submit());
  }
  if (form && timeframeSelect) {
    timeframeSelect.addEventListener("change", () => form.submit());
  }

  if (remind) {
    remind.addEventListener("click", async () => {
      const symbol = (select && select.value) || remind.dataset.symbol || "";
      if (!symbol) {
        say("Choose a pair first.", true);
        return;
      }
      const timeframe =
        (timeframeSelect && timeframeSelect.value) || remind.dataset.timeframe || "";
      remind.disabled = true;
      try {
        const answer = await window.BeaconApi.request("/api/signal-dashboard/remind", {
          method: "POST",
          body: JSON.stringify({ symbol, timeframe }),
        });
        say(answer.message || "Reminder queued.");
      } catch (error) {
        say(error.message || "The reminder could not be sent.", true);
      } finally {
        remind.disabled = false;
      }
    });
  }

  // Load initial FVG execution state.
  (async () => {
    try {
      const answer = await window.BeaconApi.request("/api/fvg-sell-setup/execution");
      setFvgToggleLabel(Boolean(answer.enabled));
    } catch (e) {
      setFvgToggleLabel(false);
    }
  })();

  if (fvgCheck) {
    fvgCheck.addEventListener("click", async () => {
      const symbol = (select && select.value) || fvgCheck.dataset.symbol || "";
      if (!symbol) {
        fvgSay("Choose a pair first.", true);
        return;
      }
      fvgCheck.disabled = true;
      try {
        const answer = await window.BeaconApi.request(
          "/api/fvg-sell-setup/check?symbol=" + encodeURIComponent(symbol)
        );
        const setup = Boolean(answer.setup);
        if (fvgStatus) fvgStatus.textContent = setup ? "Setup detected." : "No setup.";
        fvgSay(setup ? "FVG sell setup detected." : "No FVG sell setup right now.");
      } catch (error) {
        fvgSay(error.message || "Could not check setup.", true);
      } finally {
        fvgCheck.disabled = false;
      }
    });
  }

  if (fvgToggle) {
    fvgToggle.addEventListener("click", async () => {
      const enabled = fvgToggle.dataset.enabled !== "1";
      fvgToggle.disabled = true;
      try {
        const answer = await window.BeaconApi.request("/api/fvg-sell-setup/execution", {
          method: "POST",
          body: JSON.stringify({ enabled }),
        });
        setFvgToggleLabel(Boolean(answer.enabled));
        fvgSay("FVG execution " + (answer.enabled ? "enabled." : "disabled."));
      } catch (error) {
        fvgSay(error.message || "Could not toggle execution.", true);
      } finally {
        fvgToggle.disabled = false;
      }
    });
  }

  // Cross-pair Signals: render server-owned snapshots for every pair.
  const crossPairRoot = document.querySelector("[data-cross-pair-signals]");
  const crossPairList = crossPairRoot?.querySelector("[data-cross-pair-list]");
  const crossPairStatus = crossPairRoot?.querySelector("[data-cross-pair-status]");
  const crossPairResult = crossPairRoot?.querySelector("[data-cross-pair-result]");
  const crossPairRefresh = crossPairRoot?.querySelector("[data-cross-pair-refresh]");

  const crossPairSay = (text, isError) => {
    if (!crossPairResult) return;
    crossPairResult.textContent = text;
    crossPairResult.classList.add("is-visible");
    crossPairResult.classList.toggle("is-error", Boolean(isError));
  };

  const fmt = (value) => (value === null || value === undefined ? "—" : value);
  const fmtPrice = (value) => {
    if (value === null || value === undefined) return "—";
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    if (Math.abs(number) > 0 && Math.abs(number) < 100) {
      return number.toLocaleString(undefined, { minimumFractionDigits: 5, maximumFractionDigits: 5 });
    }
    return number.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };

  const renderCrossPairCard = (item) => {
    const card = document.createElement("article");
    card.className = "signal-card signal-card--stack";

    const head = document.createElement("div");
    const symbol = document.createElement("strong");
    symbol.textContent = item.symbol;
    const timeframe = document.createElement("div");
    timeframe.className = "muted";
    timeframe.textContent = String(item.timeframe || "").toUpperCase();
    head.appendChild(symbol);
    head.appendChild(timeframe);

    const upgrade = Boolean(item.upgrade_required);

    if (!upgrade) {
      const grid = document.createElement("div");
      grid.className = "opportunity-grid";
      const snap = item.snapshot || {};
      const cells = [
        ["Action", snap.suggested_action || "—"],
        ["Confidence", snap.confidence != null ? Math.round(Number(snap.confidence) * 100) + "%" : "—"],
        ["Price", fmtPrice(snap.latest_price)],
        ["Stop", fmtPrice(snap.stop_loss)],
        ["Target", fmtPrice(snap.take_profit)],
        ["Regime", snap.regime || "—"],
      ];
      cells.forEach(([label, value]) => {
        const cell = document.createElement("div");
        cell.className = "opportunity-cell";
        const span = document.createElement("span");
        span.textContent = label;
        const strong = document.createElement("b");
        strong.textContent = String(value);
        cell.appendChild(span);
        cell.appendChild(strong);
        grid.appendChild(cell);
      });
      card.appendChild(head);
      card.appendChild(grid);
    } else {
      const note = document.createElement("p");
      note.className = "muted";
      note.textContent = "Upgrade to view buy or sell signals for this pair.";
      card.appendChild(head);
      card.appendChild(note);
    }

    if (item.error) {
      const err = document.createElement("p");
      err.className = "muted";
      err.textContent = item.error;
      card.appendChild(err);
    }

    const actions = document.createElement("div");
    actions.className = "button-row";
    const view = document.createElement("a");
    view.className = "btn btn--sm";
    view.href = "/ui/signal-dashboard?symbol=" + encodeURIComponent(item.symbol) +
      "&timeframe=" + encodeURIComponent(item.timeframe || "1h");
    view.textContent = "View";
    actions.appendChild(view);

    if (!upgrade) {
      const remindBtn = document.createElement("button");
      remindBtn.type = "button";
      remindBtn.className = "btn btn--sm btn--ghost";
      remindBtn.textContent = "Remind me";
      remindBtn.addEventListener("click", async () => {
        remindBtn.disabled = true;
        try {
          const answer = await window.BeaconApi.request("/api/signal-dashboard/remind", {
            method: "POST",
            body: JSON.stringify({ symbol: item.symbol, timeframe: item.timeframe || "1h" }),
          });
          crossPairSay(answer.message || "Reminder queued.");
        } catch (error) {
          crossPairSay(error.message || "The reminder could not be sent.", true);
        } finally {
          remindBtn.disabled = false;
        }
      });
      actions.appendChild(remindBtn);
    }

    card.appendChild(actions);
    crossPairList.appendChild(card);
  };

  const watchSymbols = () => [...new Set([...document.querySelectorAll("[data-watch-symbol]")].map((row) => row.dataset.watchSymbol).filter(Boolean))];

  const PAGE_SIZE = 3;
  let crossPairOrdered = [];
  let crossPairCursor = 0;
  let crossPairMoreButton = null;

  const ensureMoreButton = () => {
    if (crossPairMoreButton) return crossPairMoreButton;
    if (!crossPairList || !crossPairList.parentNode) return null;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn--sm btn--ghost";
    button.textContent = "Load more";
    button.dataset.crossPairMore = "1";
    button.style.marginTop = "0.5rem";
    button.addEventListener("click", () => loadCrossPairPage(false));
    crossPairList.parentNode.insertBefore(button, crossPairList.nextSibling);
    crossPairMoreButton = button;
    return button;
  };

  const setMoreVisible = (visible) => {
    const button = ensureMoreButton();
    if (!button) return;
    button.hidden = !visible;
    button.disabled = !visible;
  };

  const loadCrossPairChunk = async (timeframe, chunk) => {
    if (!chunk.length) return [];
    const params = new URLSearchParams();
    params.set("timeframe", timeframe);
    params.set("symbols", chunk.join(","));
    const data = await window.BeaconApi.request(
      "/api/signals/opportunities?" + params.toString()
    );
    return data.items || [];
  };

  const loadCrossPairPage = async (reset) => {
    if (!crossPairList) return;
    const timeframe = (timeframeSelect && timeframeSelect.value) || "1h";
    if (reset) {
      crossPairList.innerHTML = "";
      crossPairCursor = 0;
      crossPairOrdered = [];
      const allSymbols = watchSymbols();
      const selected = (select && select.value) || "";
      crossPairOrdered = selected && allSymbols.includes(selected)
        ? [selected, ...allSymbols.filter((item) => item !== selected)]
        : allSymbols;
      setMoreVisible(false);
      if (!crossPairOrdered.length) {
        crossPairStatus.textContent = "No pairs available.";
        return;
      }
    }
    if (!crossPairOrdered.length) return;
    const chunk = crossPairOrdered.slice(crossPairCursor, crossPairCursor + PAGE_SIZE);
    if (!chunk.length) {
      setMoreVisible(false);
      crossPairStatus.textContent = crossPairList.children.length ? "" : "No pairs available.";
      return;
    }
    crossPairStatus.textContent = crossPairCursor === 0 ? "Loading…" : "Loading more…";
    try {
      const items = await loadCrossPairChunk(timeframe, chunk);
      items.forEach(renderCrossPairCard);
      crossPairCursor += chunk.length;
      const hasMore = crossPairCursor < crossPairOrdered.length;
      setMoreVisible(hasMore);
      crossPairStatus.textContent = crossPairList.children.length ? "" : "No pairs available.";
    } catch (error) {
      crossPairStatus.textContent = error.message || "Could not load signals.";
      setMoreVisible(false);
    }
  };

  const loadCrossPair = async () => {
    await loadCrossPairPage(true);
  };

  // Timeframe chips drive the existing pair form.
  document.querySelectorAll("[data-timeframe-chip]").forEach((button) => {
    button.addEventListener("click", () => {
      const value = button.getAttribute("data-timeframe-chip");
      const select = document.querySelector("#signal-timeframe");
      if (select && value) {
        select.value = value;
        const form = document.querySelector("#signal-pair-form");
        if (form) form.submit();
      }
    });
  });

  // Overlay toggles use the server-computed FVG zones already loaded into the chart.
  document.querySelectorAll("[data-overlay-toggle='fvg']").forEach((button) => {
    button.addEventListener("click", () => {
      const enabled = window.BeaconChart ? window.BeaconChart.toggleFvg() : false;
      button.classList.toggle("is-active", enabled);
      button.setAttribute("aria-pressed", enabled ? "true" : "false");
    });
  });

  // Reflect the saved FVG overlay state on the toggle button.
  window.setTimeout(() => {
    document.querySelectorAll("[data-overlay-toggle='fvg']").forEach((button) => {
      const enabled = window.BeaconChart ? window.BeaconChart.fvgEnabled() : true;
      button.classList.toggle("is-active", enabled);
      button.setAttribute("aria-pressed", enabled ? "true" : "false");
    });
  }, 0);

  if (crossPairRefresh) crossPairRefresh.addEventListener("click", loadCrossPair);
  if (crossPairRoot) loadCrossPair();
})();