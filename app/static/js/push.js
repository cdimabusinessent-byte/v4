/* Web push opt-in. Permission is optional, revocable, and bound to this device. */
(() => {
  "use strict";

  const panels = Array.from(document.querySelectorAll("[data-push-panel]"));
  if (!panels.length) return;

  const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  let publicKey = "";

  function button(label, onClick, className) {
    const node = document.createElement("button");
    node.type = "button";
    node.className = className;
    node.textContent = label;
    node.addEventListener("click", onClick);
    return node;
  }

  function renderPanel(panel, state, message) {
    panel.textContent = "";
    const text = document.createElement("p");
    text.className = "push-panel-text";
    text.textContent = message;
    panel.append(text);
    if (state === "on") {
      panel.append(button("Send test alert", sendTest, "btn btn--ghost btn--sm"));
      panel.append(button("Turn off alerts", unsubscribe, "btn btn--ghost btn--sm"));
    } else if (state === "off") {
      panel.append(button("Enable alerts", subscribe, "btn btn--primary btn--sm"));
    } else if (state === "blocked") {
      // Browsers do not let a page reopen the permission prompt once denied.
      panel.append(button("Check again", start, "btn btn--ghost btn--sm"));
    }
  }

  function render(state, message) {
    panels.forEach((panel) => renderPanel(panel, state, message));
  }

  function keyBytes(value) {
    const padded = value.replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(padded + "=".repeat((4 - (padded.length % 4)) % 4));
    return Uint8Array.from(raw, (character) => character.charCodeAt(0));
  }

  async function registration() {
    return (await navigator.serviceWorker.getRegistration("/")) || (await navigator.serviceWorker.ready);
  }

  // The server must know this endpoint. A stored browser subscription alone is
  // not enough, so every start and opt-in sends it again (the server upserts).
  async function saveSubscription(subscription) {
    await BeaconApi.request("/api/push/subscriptions", {
      method: "POST",
      body: JSON.stringify({ ...subscription.toJSON(), device_label: navigator.platform || "Browser" }),
    });
  }

  async function subscribe() {
    try {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        render(
          "blocked",
          "Alerts are blocked for this site. Open the browser site settings, allow notifications for Beacon, then return here and tap Check again.",
        );
        return;
      }
      const reg = await registration();
      const subscription = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: keyBytes(publicKey),
      });
      await saveSubscription(subscription);
      render("on", "Alerts are on for this device. Each alert opens the page it refers to.");
    } catch (error) {
      render("off", `Alerts are off: ${error.message}`);
    }
  }

  async function unsubscribe() {
    try {
      const reg = await registration();
      const subscription = await reg.pushManager.getSubscription();
      if (subscription) {
        await BeaconApi.request("/api/push/subscriptions/revoke", {
          method: "POST",
          body: JSON.stringify({ endpoint: subscription.endpoint }),
        });
        await subscription.unsubscribe();
      }
      render("off", "Alerts are off for this device.");
    } catch (error) {
      render("on", `Could not turn alerts off: ${error.message}`);
    }
  }

  async function sendTest() {
    try {
      await BeaconApi.request("/api/push/test", { method: "POST", body: JSON.stringify({}) });
      render("on", "Test alert queued. It arrives even when this page is in the background.");
    } catch (error) {
      render("on", `Test alert failed: ${error.message}`);
    }
  }

  async function start() {
    if (!supported) {
      render("unsupported", "This browser cannot show alerts.");
      return;
    }
    if (Notification.permission === "denied") {
      render(
        "blocked",
        "Alerts are blocked for this site. Open the browser site settings, allow notifications for Beacon, then tap Check again.",
      );
      return;
    }
    try {
      const key = await BeaconApi.request("/api/push/key");
      publicKey = key.public_key || "";
      if (!key.enabled) {
        render("unsupported", "Alerts are not configured on this server.");
        return;
      }
      const reg = await navigator.serviceWorker.ready;
      const subscription = await reg.pushManager.getSubscription();
      if (subscription) {
        await saveSubscription(subscription);
        render("on", "Alerts are on for this device.");
      } else if (Notification.permission === "granted") {
        render("off", "Notifications are allowed. Turn on alerts for this device.");
      } else {
        render("off", "Get a short alert when an incident needs an operator. No balances or tickets are sent.");
      }
    } catch (error) {
      render("off", `Alerts are unavailable: ${error.message}`);
    }
  }

  void start();
})();
