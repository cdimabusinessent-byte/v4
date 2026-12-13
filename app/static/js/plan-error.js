// A 402 or 429 answer is a plan message, not a stack of JSON. Render the same
// locked panel the pages use, with the server's own message, feature and reset
// time. Every element is built with textContent, so a server string stays text.
(() => {
  "use strict";

  const PLAN_STATUSES = new Set([402, 429]);
  const PLAN_CODES = new Set(["PLAN_REQUIRED", "QUOTA_EXCEEDED"]);

  const payloadOf = (error) => (error && typeof error.payload === "object" && error.payload) || null;
  const isPlanError = (error) => {
    const payload = payloadOf(error);
    if (payload && PLAN_CODES.has(payload.code)) return true;
    return Boolean(error && PLAN_STATUSES.has(error.status));
  };

  const resetText = (value) => {
    if (!value) return "at the start of the next period";
    const when = new Date(value);
    if (Number.isNaN(when.getTime())) return "at the start of the next period";
    return when.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  };

  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  function build(error) {
    const payload = payloadOf(error) || {};
    const quota = payload.code === "QUOTA_EXCEEDED" || error.status === 429;
    const section = element("section", "locked-panel locked-panel--inline");
    section.setAttribute("role", "note");
    section.setAttribute("aria-label", quota ? "Plan limit reached" : "Locked feature");

    const body = element("div", "locked-panel__body");
    body.append(element("div", "eyebrow", quota ? "Plan limit" : "Plan upgrade"));

    if (quota) {
      body.append(element("h3", null, `${payload.metric_label || "Plan"} limit reached`));
      body.append(element("p", null, payload.message || error.message));
      const used = Number.isFinite(payload.used) ? payload.used : null;
      const limit = Number.isFinite(payload.limit) ? payload.limit : null;
      const counts = used !== null && limit !== null ? `${used} of ${limit} used. ` : "";
      body.append(element("p", "muted", `${counts}Resets ${resetText(payload.resets_at)}.`));
    } else {
      body.append(element("h3", null, payload.feature_label || payload.feature || "This feature"));
      body.append(element("p", null, payload.message || error.message));
      const names = Array.isArray(payload.required_plan_names) ? payload.required_plan_names.filter(Boolean) : [];
      const plans = names.length ? names.join(", ") : (payload.required_plans || []).join(", ");
      body.append(
        element("p", "muted", plans ? `Included from ${plans} and higher plans.` : "Choose a plan that includes this feature."),
      );
    }

    const link = element("a", "btn btn--primary", quota ? "See plan and usage" : "Compare plans");
    link.href = quota ? "/ui/billing" : "/pricing";
    section.append(body, link);
    return section;
  }

  /** Replace a result panel with the locked panel. Returns false when the
   *  error is not a plan refusal, so the caller can print the plain message. */
  function render(node, error) {
    if (!node || !isPlanError(error)) return false;
    node.replaceChildren(build(error));
    node.classList.remove("is-error");
    node.classList.add("is-visible", "is-plan-error");
    return true;
  }

  /** Render into the selector, or print the plain error text. */
  function show(selector, error, fallback) {
    const node = typeof selector === "string" ? document.querySelector(selector) : selector;
    if (render(node, error)) return;
    if (fallback) fallback(error);
  }

  window.BeaconPlanError = { isPlanError, render, show };
})();
