(function () {
  "use strict";

  function init() {
    const tokenEl = document.getElementById("invite-token-data");
    const token = tokenEl ? JSON.parse(tokenEl.textContent || '""') : "";
    const summary = document.querySelector("#invite-summary");
    const box = document.querySelector("#invite-details");
    const button = document.querySelector("#invite-accept");
    const say = (text, isError) => {
      if (!box) return;
      box.textContent = text;
      box.classList.add("is-visible");
      box.classList.toggle("is-error", Boolean(isError));
    };

    (async () => {
      try {
        const answer = await window.BeaconApi.request(
          `/api/invites/${encodeURIComponent(token)}`
        );
        if (summary) {
          summary.textContent = `${answer.invited_by || "Someone"} invited ${answer.email} to join as ${String(answer.role || "").toLowerCase()}.`;
        }
        if (answer.needs_account && button) button.disabled = true;
        if (answer.needs_account)
          say("No account yet for this email. Create one at /login, then open this invite again.", true);
      } catch (error) {
        if (summary) summary.textContent = "This invite link does not work.";
        if (button) button.disabled = true;
        say(error.message || "This invite is not valid.", true);
      }
    })();

    if (button) {
      button.addEventListener("click", async () => {
        try {
          await window.BeaconApi.request("/api/invites/accept", {
            method: "POST",
            body: JSON.stringify({ token }),
          });
          say("You joined. You can switch to the new workspace from your account, or choose it at sign-in.");
        } catch (error) {
          say(error.message || "The invite could not be accepted.", true);
        }
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
