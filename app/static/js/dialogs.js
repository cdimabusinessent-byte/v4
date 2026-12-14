(() => {
  const dialog = document.querySelector("#confirmation-dialog");
  if (!dialog) return;
  const title = dialog.querySelector("[data-dialog-title]");
  const message = dialog.querySelector("[data-dialog-message]");
  const phraseField = dialog.querySelector("[data-dialog-phrase-field]");
  const phraseInput = dialog.querySelector("[data-dialog-phrase-input]");
  const reasonField = dialog.querySelector("[data-dialog-reason-field]");
  const reasonInput = dialog.querySelector("[data-dialog-reason-input]");
  const confirm = dialog.querySelector("[data-dialog-confirm]");
  const notice = dialog.querySelector("[data-dialog-notice]");
  const offline = () => navigator.onLine === false;
  let resolver = null;
  function close(value) { dialog.close(); if (resolver) resolver(value); resolver = null; }
  dialog.querySelector("[data-dialog-cancel]").addEventListener("click", () => close(false));
  // Escape closes a native dialog without running our handlers. Settle the
  // pending promise so awaited flows do not hang.
  dialog.addEventListener("close", () => {
    document.documentElement.classList.remove("dialog-open");
    if (resolver) {
      resolver(false);
      resolver = null;
    }
  });
  confirm.addEventListener("click", () => {
    if (offline()) {
      // The dialog may stay open if the connection drops after it opens.
      if (notice) { notice.textContent = "No connection. Reconnect before you confirm."; notice.hidden = false; }
      return;
    }
    const required = phraseInput.dataset.required || "";
    if (required && phraseInput.value.trim() !== required) { phraseInput.setCustomValidity(`Type ${required} to continue.`); phraseInput.reportValidity(); return; }
    if (!reasonField.hidden && reasonInput.value.trim().length < 3) { reasonInput.setCustomValidity("Provide an audit reason of at least three characters."); reasonInput.reportValidity(); return; }
    close(reasonField.hidden ? true : { confirmed: true, reason: reasonInput.value.trim() });
  });
  window.BeaconConfirm = ({ heading, detail, phrase = "", danger = false, requireReason = false }) => new Promise((resolve) => {
    if (offline()) {
      // Never open a confirmation that cannot be sent.
      window.dispatchEvent(new CustomEvent("beacon:offline-blocked", { detail: { message: "No connection. Reconnect before you confirm an action." } }));
      resolve(false);
      return;
    }
    resolver = resolve; title.textContent = heading; message.textContent = detail;
    if (notice) { notice.hidden = true; notice.textContent = ""; }
    phraseField.hidden = !phrase; phraseInput.value = ""; phraseInput.dataset.required = phrase;
    reasonField.hidden = !requireReason; reasonInput.value = ""; reasonInput.setCustomValidity("");
    confirm.classList.toggle("btn--danger", danger); confirm.classList.toggle("btn--primary", !danger);
    document.documentElement.classList.add("dialog-open");
    dialog.showModal();
  });
})();
