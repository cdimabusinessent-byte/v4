(() => {
  "use strict";
  const result = document.querySelector("#members-result");
  const linkRow = document.querySelector("#member-invite-link-row");
  const linkText = document.querySelector("#member-invite-link");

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
      if (answer && answer.email_sent) {
        say("Done. The invite email was sent.");
      } else {
        say("Done. Copy the invite link and send it yourself.");
      }
      if (answer && answer.invite_url) {
        if (linkRow) linkRow.hidden = false;
        if (linkText) linkText.textContent = answer.invite_url;
      } else {
        reloadAfterMessage();
      }
      return answer;
    } catch (error) {
      if (window.BeaconPlanError && window.BeaconPlanError.render(result, error)) return null;
      say(error.message || "The request failed.", true);
      return null;
    }
  }

  document.querySelector("#member-invite")?.addEventListener("click", () => {
    const email = document.querySelector("#member-email")?.value || "";
    const role = document.querySelector("#member-role")?.value || "VIEWER";
    void post("/api/tenant/members/invites", { email, role });
  });

  document.querySelectorAll("[data-invite-resend]").forEach((button) => {
    button.addEventListener("click", () => {
      void post(`/api/tenant/members/invites/${button.dataset.inviteResend}/resend`, null);
    });
  });

  document.querySelectorAll("[data-invite-revoke]").forEach((button) => {
    button.addEventListener("click", () => {
      void post(`/api/tenant/members/invites/${button.dataset.inviteRevoke}/revoke`, null);
    });
  });

  document.querySelectorAll("[data-member-remove]").forEach((button) => {
    button.addEventListener("click", () => {
      const ok = window.confirm("Remove this person? Their sign-in stops at once.");
      if (!ok) return;
      void post(`/api/tenant/members/${button.dataset.memberRemove}/remove`, null);
    });
  });

  document.querySelectorAll("[data-member-role-select]").forEach((select) => {
    select.addEventListener("change", () => {
      void post(`/api/tenant/members/${select.dataset.memberRoleSelect}/role`, { role: select.value });
    });
  });
})();
