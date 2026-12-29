// A 402 or 429 answer is a plan message, not a stack of JSON. Replace the result
// panel with the same locked panel the pages use. Every element is built with
// textContent, so a server string stays text.
(() => {
  "use strict";

  const PLAN_CODES = new Set(["PLAN_REQUIRED", "QUOTA_EXCEEDED", "CREDITS_EXHAUSTED"]);
  const PLAN_STATUSES = new Set([402, 429]);

  const resetText = (value) => {
    const when = new Date(value);
    if (!value || Number.isNaN(when.getTime())) return "at the start of the next period";
    return when.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  };

  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  function build(payload, error) {
    const quota = payload.code === "QUOTA_EXCEEDED";
    const section = element("section", "locked-panel");
    section.setAttribute("role", "note");
    section.setAttribute("aria-label", quota ? "Plan limit reached" : "Locked feature");

    const body = element("div", "locked-panel__body");
    body.append(element("div", "eyebrow", quota ? "Plan limit" : "Plan upgrade"));
    if (quota) {
      body.append(element("h3", null, `${payload.metric_label || "Plan"} limit reached`));
      body.append(element("p", null, payload.message || error.message));
      const used = payload.used != null && payload.limit != null;
      const counts = used ? `${payload.used} of ${payload.limit} used. ` : "";
      body.append(element("p", "muted", `${counts}Resets ${resetText(payload.resets_at)}.`));
    } else {
      body.append(element("h3", null, payload.feature_label || "This feature"));
      body.append(element("p", null, payload.message || error.message));
      const names = (payload.required_plan_names || []).join(", ");
      const unlock = names ? `Included from ${names} and higher plans.` : "Choose a plan that includes this feature.";
      body.append(element("p", "muted", unlock));
    }

    const credits = payload.code === "CREDITS_EXHAUSTED";
    if (credits) {
      body.append(element("h3", null, `${payload.bucket || "This"} credits`));
      body.append(element("p", null, payload.message || error.message));
      body.append(element("p", "muted", `${payload.balance || 0} available, ${payload.cost || 0} needed. Resets ${resetText(payload.resets_at)}.`));
      const topup = element("a", "btn btn--primary", "Top up $5");
      topup.href = `/ui/billing?topup=${encodeURIComponent(payload.bucket || "trading")}`;
      section.append(body, topup);
      return section;
    }

    const link = element("a", "btn btn--primary", quota ? "See plan and usage" : "Compare plans");
    link.href = quota ? "/ui/billing" : "/pricing";
    section.append(body, link);
    return section;
  }

  /** Replace a result panel with the locked panel. Returns false when the error
   *  is not a plan refusal, so the caller can show the plain message. */
  function render(node, error) {
    const payload = error && error.payload && typeof error.payload === "object" ? error.payload : {};
    if (!node) return false;
    if (!PLAN_CODES.has(payload.code) && !(error && PLAN_STATUSES.has(error.status))) return false;
    node.replaceChildren(build(payload, error));
    node.classList.remove("is-error");
    node.classList.add("is-visible");
    return true;
  }

  window.BeaconPlanError = { render };
})();
