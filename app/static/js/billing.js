(() => {
  "use strict";
  const result = document.querySelector("#billing-result");

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
    result.scrollIntoView({ block: "center" });
  };

  async function post(path, body) {
    try {
      const answer = await window.BeaconApi.request(path, {
        method: "POST",
        body: body ? JSON.stringify(body) : undefined,
      });
      if (answer && answer.url) {
        window.location.assign(answer.url);
        return true;
      }
      say("The request was accepted.");
      return true;
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return false;
      say(error.message || "The request failed.", true);
      return false;
    }
  }

  document.querySelectorAll("button").forEach((button) => {
    if (!button.dataset.billingTrial) return;
    button.addEventListener("click", async () => {
      const answer = window.confirm("Start a free trial of the Trader plan? One trial per account.");
      if (!answer) return;
      if (await post("/api/billing/trial", { plan_code: button.dataset.billingTrial })) {
        window.setTimeout(() => window.location.reload(), 3000);
      }
    });
  });

  document.querySelectorAll("[data-billing-checkout]").forEach((button) => {
    button.addEventListener("click", () => {
      const provider = document.querySelector("#billing-provider");
      say("Opening the payment page…");
      void post("/api/billing/checkout", {
        plan_code: button.dataset.billingCheckout,
        provider: provider ? provider.value : undefined,
      });
    });
  });

  document.querySelectorAll("[data-topup-checkout]").forEach((button) => {
    button.addEventListener("click", () => {
      const bucket = document.querySelector("#topup-bucket");
      const provider = document.querySelector("#billing-provider");
      say("Opening the payment page…");
      void post("/api/billing/credits/topup", {
        bucket: bucket ? bucket.value : "trading",
        pack_code: button.dataset.topupCheckout,
        provider: provider ? provider.value : undefined,
      });
    });
  });

  // A plan picked before sign-up arrives as ?plan=TRADER. Say so, so the
  // user confirms that plan instead of hunting for it.
  const wanted = new URLSearchParams(window.location.search).get("plan");
  if (wanted) {
    const known = ["TRADER", "DESK"].includes(wanted.toUpperCase());
    if (known) {
      say("You picked the " + wanted.toUpperCase() + " plan before sign-up. Choose it below to pay, or stay on free Paper.");
    }
  }

  document.querySelector("#billing-portal")?.addEventListener("click", () => {
    say("Opening your payment provider…");
    void post("/api/billing/portal", null);
  });

  const shareResult = document.querySelector("#referral-share-result");
  const sayShare = (text, isError) => {
    if (!shareResult) return;
    shareResult.textContent = text;
    shareResult.classList.add("is-visible");
    shareResult.classList.toggle("is-error", Boolean(isError));
  };

  const copyText = async (text) => {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const field = document.createElement("textarea");
    field.value = text;
    field.setAttribute("readonly", "");
    field.style.position = "fixed";
    field.style.opacity = "0";
    document.body.appendChild(field);
    field.select();
    const ok = document.execCommand("copy");
    field.remove();
    if (!ok) throw new Error("Copy failed.");
  };

  document.querySelectorAll("[data-copy-referral]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await copyText(button.getAttribute("data-copy-referral") || "");
        sayShare("Referral code copied.");
      } catch (error) {
        sayShare("Could not copy the referral code.", true);
      }
    });
  });

  document.querySelectorAll("[data-copy-referral-link]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await copyText(button.getAttribute("data-copy-referral-link") || "");
        sayShare("Referral link copied.");
      } catch (error) {
        sayShare("Could not copy the referral link.", true);
      }
    });
  });
})();

(() => {
  const loadLedger = async () => {
    const table = document.getElementById("credit-ledger-table");
    if (!table) return;
    const body = table.querySelector("tbody");
    try {
      const data = await window.BeaconApi.request("/api/billing/credits/ledger");
      const rows = Array.isArray(data.transactions) ? data.transactions : [];
      if (!body) return;
      body.replaceChildren();
      if (!rows.length) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 4;
        td.className = "empty-state";
        td.textContent = "No credit changes yet.";
        tr.appendChild(td);
        body.appendChild(tr);
        return;
      }
      rows.forEach((row) => {
        const tr = document.createElement("tr");
        const time = document.createElement("td");
        time.textContent = row.created_at ? row.created_at.slice(0, 19).replace("T", " ") : "—";
        const bucket = document.createElement("td");
        bucket.textContent = row.bucket;
        const amount = document.createElement("td");
        amount.textContent = row.amount;
        const reason = document.createElement("td");
        reason.textContent = row.reason;
        tr.append(time, bucket, amount, reason);
        body.appendChild(tr);
      });
    } catch (error) {
      if (body) body.replaceChildren();
    }
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", loadLedger);
  } else {
    loadLedger();
  }
})();
