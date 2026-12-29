(() => {
  "use strict";
  const form = document.querySelector("#register-form");
  const result = document.querySelector("#register-result");
  const nameInput = document.querySelector("#name");
  const emailInput = document.querySelector("#email");
  const passwordInput = document.querySelector("#password");
  const confirmInput = document.querySelector("#password-confirm");
  const planInput = document.querySelector("#register-plan");
  const submitButton = document.querySelector("#register-submit");
  let busy = false;

  const say = (text, isError) => {
    if (!result) return;
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
  };
  const setBusy = (value) => {
    busy = value;
    if (submitButton) submitButton.disabled = value;
  };

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    // The form has novalidate: the browser does not block the submit
    // event or show its own bubbles. Check each field here so every
    // failure lands in the result box above the button.
    const checks = [
      [nameInput, "Enter your name."],
      [emailInput, "Enter a valid email address."],
      [passwordInput, "Password needs at least 8 characters."],
      [confirmInput, "Repeat your password."],
    ];
    for (const [input, message] of checks) {
      if (input && !input.checkValidity()) {
        say(message, true);
        input.focus();
        return;
      }
    }
    if (passwordInput.value !== confirmInput.value) {
      say("The two passwords do not match.", true);
      return;
    }
    setBusy(true);
    try {
      say("Creating your account...");
      const referralCode = new URLSearchParams(window.location.search).get("ref") || new URLSearchParams(window.location.search).get("referral") || undefined;
      const response = await fetch("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: emailInput.value,
          password: passwordInput.value,
          display_name: nameInput.value || undefined,
          device_name: "Beacon Web",
          referral_code: referralCode,
        }),
      });
      const body = await response.json();
      if (!response.ok) {
        say(body.detail || "Sign-up failed. Try again, or sign in if you already have an account.", true);
        return;
      }
      if (body.csrf_token) sessionStorage.setItem("beacon.csrfToken", body.csrf_token);
      say("Account created. Opening the plan page...");
      // A paid plan was picked before sign-up: remember it, then the
      // billing page shows it as the choice to confirm. No plan was
      // picked: the billing page still asks the user to choose.
      const plan = (planInput?.value || "").trim().toUpperCase();
      const target = plan ? "/ui/billing?plan=" + encodeURIComponent(plan) : "/ui/billing";
      window.setTimeout(() => window.location.assign(target), 600);
    } catch (error) {
      say("Sign-up failed. Check your connection and try again.", true);
    } finally {
      setBusy(false);
    }
  });
})();
