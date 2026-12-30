(() => {
  "use strict";
  const toggle = document.getElementById("share-toggle");
  const button = document.getElementById("copy-track-record");
  const status = document.getElementById("track-record-status");
  const card = document.getElementById("track-record-card") || document.querySelector("[data-mobile-title='Track record']");
  if (!toggle || !button || !status) return;
  toggle.checked = localStorage.getItem("track-record-share") === "1";
  toggle.addEventListener("change", () => localStorage.setItem("track-record-share", toggle.checked ? "1" : "0"));
  button.addEventListener("click", async () => {
    const text = card ? card.textContent.replace(/\s+/g, " ").trim() : "Beacon simulated paper track record. Simulated results. Not real trading results.";
    try { await navigator.clipboard.writeText(text); status.textContent = "Summary copied."; }
    catch (error) { status.textContent = "Copy failed."; }
  });
})();
