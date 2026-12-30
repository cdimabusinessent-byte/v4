(() => {
  "use strict";
  const result = document.querySelector("#billing-result");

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

  document.querySelectorAll("[data-billing-trial]").forEach((button) => {
    button.addEventListener("click", async () => {
      const answer = window.confirm("Start a free trial of the Trader plan? One trial per account.");
      if (!answer) return;
      if (await post("/api/billing/trial", { plan_code: button.dataset.billingTrial })) {
        reloadAfterMessage();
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
})();
