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
        return;
      }
      say("The request was accepted.");
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return;
      say(error.message || "The request failed.", true);
    }
  }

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

  document.querySelectorAll("[data-billing-trial]").forEach((button) => {
    button.addEventListener("click", async () => {
      const answer = window.confirm("Start a free trial of the Trader plan? One trial per account.");
      if (!answer) return;
      await post("/api/billing/trial", { plan_code: button.dataset.billingTrial });
      if (result && !result.classList.contains("is-error")) reloadAfterMessage();
    });
  });

  document.querySelector("#billing-portal")?.addEventListener("click", () => {
    say("Opening your payment provider…");
    void post("/api/billing/portal", null);
  });
})();
