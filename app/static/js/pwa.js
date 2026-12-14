/* Install prompt, service-worker registration and update notice. No private data is stored here. */
(() => {
  "use strict";

  const DISMISS_KEY = "beacon.install.dismissed";
  const standalone = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;

  function banner(message, actionLabel, onAction, rememberDismissal = false) {
    const existing = document.querySelector(".pwa-banner");
    if (existing) existing.remove();
    const element = document.createElement("aside");
    element.className = "pwa-banner";
    element.setAttribute("role", "status");
    const text = document.createElement("span");
    text.textContent = message;
    element.append(text);
    if (actionLabel && onAction) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn btn--primary btn--sm";
      button.textContent = actionLabel;
      button.addEventListener("click", onAction);
      element.append(button);
    }
    const close = document.createElement("button");
    close.type = "button";
    close.className = "pwa-banner-close";
    close.setAttribute("aria-label", "Dismiss");
    close.textContent = "×";
    close.addEventListener("click", () => {
      // Only an install banner counts as declining the install prompt.
      if (rememberDismissal) localStorage.setItem(DISMISS_KEY, "1");
      element.remove();
    });
    element.append(close);
    document.body.append(element);
  }

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", async () => {
      try {
        const registration = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
        const promptUpdate = (worker) => {
          banner("A new version of Beacon is ready.", "Update", () => {
            worker.postMessage("SKIP_WAITING");
            window.location.reload();
          });
        };
        if (registration.waiting) promptUpdate(registration.waiting);
        registration.addEventListener("updatefound", () => {
          const worker = registration.installing;
          if (!worker) return;
          worker.addEventListener("statechange", () => {
            if (worker.state === "installed" && navigator.serviceWorker.controller) promptUpdate(worker);
          });
        });
      } catch (error) {
        console.warn("Service worker registration failed", error);
      }
    });
  }

  if (standalone || localStorage.getItem(DISMISS_KEY) === "1") return;

  let deferredPrompt = null;
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event;
    banner(
      "Install Beacon for a full-screen app.",
      "Install",
      async () => {
        deferredPrompt.prompt();
        await deferredPrompt.userChoice;
        deferredPrompt = null;
        document.querySelector(".pwa-banner")?.remove();
      },
      true,
    );
  });

  const isIos = /iphone|ipad|ipod/i.test(navigator.userAgent);
  if (isIos && !standalone) {
    window.setTimeout(() => {
      banner("Install Beacon: tap Share, then Add to Home Screen.", null, null, true);
    }, 6000);
  }
})();
