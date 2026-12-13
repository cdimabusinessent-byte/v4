// UI-2, step 6: a 401 opens a small sign-in sheet over the page instead of
// throwing a red block. The page stays behind the sheet. After sign-in the
// page reloads, so server data is fresh. No write is replayed by itself:
// the person presses the control again, now signed in.
(() => {
  "use strict";
  const RETURN_KEY = "beacon.returnTo";
  let open = false;
  let lastError = null;

  const build = () => {
    const dialog = document.createElement("dialog");
    dialog.className = "dialog reauth-dialog";
    dialog.id = "reauth-dialog";
    dialog.setAttribute("aria-labelledby", "reauth-title");

    const header = document.createElement("div");
    header.className = "dialog-header";
    const title = document.createElement("h2");
    title.id = "reauth-title";
    title.textContent = "Sign in again";
    header.append(title);

    const body = document.createElement("div");
    body.className = "dialog-body stack";
    const note = document.createElement("p");
    note.className = "muted";
    note.id = "reauth-note";
    note.textContent = "Your session ended. Sign in to continue. The page behind this sheet is unchanged.";
    const form = document.createElement("form");
    form.className = "stack";
    form.id = "reauth-form";
    const emailField = document.createElement("div");
    emailField.className = "field";
    const emailLabel = document.createElement("label");
    emailLabel.htmlFor = "reauth-email";
    emailLabel.textContent = "Email";
    const email = document.createElement("input");
    email.className = "input";
    email.id = "reauth-email";
    email.type = "email";
    email.autocomplete = "username";
    email.required = true;
    emailField.append(emailLabel, email);
    const passwordField = document.createElement("div");
    passwordField.className = "field";
    const passwordLabel = document.createElement("label");
    passwordLabel.htmlFor = "reauth-password";
    passwordLabel.textContent = "Password";
    const password = document.createElement("input");
    password.className = "input";
    password.id = "reauth-password";
    password.type = "password";
    password.autocomplete = "current-password";
    password.required = true;
    passwordField.append(passwordLabel, password);
    const result = document.createElement("div");
    result.className = "result-panel";
    result.id = "reauth-result";
    result.setAttribute("role", "status");
    result.setAttribute("aria-live", "polite");
    const submit = document.createElement("button");
    submit.className = "btn btn--primary";
    submit.type = "submit";
    submit.textContent = "Sign in and continue";
    form.append(emailField, passwordField, result, submit);
    body.append(note, form);

    const actions = document.createElement("div");
    actions.className = "dialog-actions";
    const cancel = document.createElement("button");
    cancel.className = "btn btn--ghost";
    cancel.type = "button";
    cancel.textContent = "Not now";
    actions.append(cancel);

    dialog.append(header, body, actions);
    document.body.append(dialog);
    return { dialog, form, email, password, result, submit, cancel, note };
  };

  let ui = null;
  const ensure = () => { if (!ui) ui = build(); return ui; };

  const say = (text, isError) => {
    const { result } = ensure();
    result.textContent = text;
    result.classList.add("is-visible");
    result.classList.toggle("is-error", Boolean(isError));
  };

  async function signIn(event) {
    event.preventDefault();
    const { email, password, submit } = ensure();
    submit.disabled = true;
    say("Signing in…", false);
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.value, password: password.value, device_name: "Beacon Web" }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        say(payload.detail || "Sign in failed. Check the email and password.", true);
        return;
      }
      if (payload.csrf_token) sessionStorage.setItem("beacon.csrfToken", payload.csrf_token);
      const back = sessionStorage.getItem(RETURN_KEY) || window.location.pathname + window.location.search;
      sessionStorage.removeItem(RETURN_KEY);
      open = false;
      window.location.assign(back);
    } catch (_error) {
      say("The sign-in request did not reach the server. Try again.", true);
    } finally {
      submit.disabled = false;
    }
  }

  function openSheet(error) {
    lastError = error || null;
    const { dialog, form, email, cancel } = ensure();
    form.onsubmit = signIn;
    cancel.onclick = () => { open = false; dialog.close(); };
    dialog.oncancel = () => { open = false; };
    sessionStorage.setItem(RETURN_KEY, window.location.pathname + window.location.search);
    if (!open) {
      open = true;
      try { dialog.showModal(); } catch (_e) { /* already open */ }
      window.setTimeout(() => email.focus(), 0);
    }
  }

  /** True when the error is a 401 and the sheet can handle it. */
  function onUnauthorized(error) {
    if (!error || error.status !== 401) return false;
    openSheet(error);
    return true;
  }

  window.BeaconReauth = { open: openSheet, onUnauthorized, returnKey: RETURN_KEY };
})();
