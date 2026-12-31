(() => {
  "use strict";
  const toggle = document.getElementById("share-toggle");
  const button = document.getElementById("copy-track-record");
  const status = document.getElementById("track-record-status");
  const row = document.getElementById("share-link-row");
  const anchor = document.getElementById("share-link-anchor");
  const revoke = document.getElementById("revoke-share-link");
  const card = document.getElementById("track-record-card") || document.querySelector("[data-mobile-title='Track record']");
  if (!toggle || !button || !status) return;

  const setLink = (link) => {
    if (row) row.hidden = !link;
    if (anchor) anchor.href = link ? link.path : "#";
    if (toggle) toggle.checked = Boolean(link);
  };

  const request = async (method) => {
    const response = await fetch("/api/paper-ledger/share-link", {
      method,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
    });
    if (!response.ok) throw new Error("Share link request failed.");
    return response.json();
  };

  toggle.addEventListener("change", async () => {
    toggle.disabled = true;
    try {
      if (toggle.checked) {
        const data = await request("POST");
        setLink(data.share_link);
        status.textContent = "Share link created. The link can be revoked at any time.";
      } else {
        await request("DELETE");
        setLink(null);
        status.textContent = "Share link revoked.";
      }
    } catch (error) {
      toggle.checked = !toggle.checked;
      status.textContent = "Could not update the share link.";
    } finally {
      toggle.disabled = false;
    }
  });

  if (revoke) {
    revoke.addEventListener("click", async () => {
      revoke.disabled = true;
      try {
        await request("DELETE");
        setLink(null);
        status.textContent = "Share link revoked.";
      } catch (error) {
        status.textContent = "Could not revoke the share link.";
      } finally {
        revoke.disabled = false;
      }
    });
  }

  button.addEventListener("click", async () => {
    const text = card ? card.textContent.replace(/\s+/g, " ").trim() : "Beacon simulated paper track record. Simulated results. Not real trading results.";
    try { await navigator.clipboard.writeText(text); status.textContent = "Summary copied."; }
    catch (error) { status.textContent = "Copy failed."; }
  });
})();
