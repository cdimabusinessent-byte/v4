/* Beacon service worker: static assets only. Private pages and APIs never enter the cache. */
const CACHE = "beacon-static-v4";
const PRECACHE = [
  "/offline",
  "/static/css/tokens.css",
  "/static/css/base.css",
  "/static/css/components.css",
  "/static/css/pages.css",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(PRECACHE)));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (event) => {
  if (event.data === "SKIP_WAITING") self.skipWaiting();
});

// The push payload stays empty on purpose. The worker asks the app for a short,
// generic list over the cookie session, so no private value sits in a push message.
self.addEventListener("push", (event) => {
  event.waitUntil((async () => {
    let items = [];
    // Nothing can be shown without permission, so do not consume the queue.
    if (self.Notification && self.Notification.permission !== "granted") return;
    try {
      const response = await fetch("/api/push/pending", { credentials: "same-origin", cache: "no-store" });
      if (response.ok) items = (await response.json()).items || [];
      console.info("Beacon push wake-up: received %d alert(s)", items.length);
    } catch (error) {
      items = [];
    }
    const first = items[0];
    await self.registration.showNotification("Beacon", {
      body: first ? first.message : "Open Beacon to review the current state.",
      icon: "/static/icons/beacon-192.png",
      badge: "/static/icons/beacon-192.png",
      tag: "beacon-alert",
      data: { url: first?.url || "/" },
    });
  })());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || "/", self.location.origin).href;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of windows) {
      if (client.url === target) return client.focus();
    }
    return self.clients.openWindow(target);
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // Private data and auth flows stay network-only.
  if (url.pathname.startsWith("/api/") || url.pathname === "/login" || url.pathname === "/logout") return;

  if (url.pathname.startsWith("/static/")) {
    // Network first so deployed CSS and scripts are never served stale.
    // The cache stays as the offline fallback and as a copy of the last good asset.
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE).then((cache) => cache.put(request, copy));
          }
          return response;
        })
        .catch(() => caches.match(request)),
    );
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(() => caches.match("/offline")));
  }
});
