// Service worker: lets the app open even when the PC can't be reached, and shows notifications
// (with Allow / Deny buttons for the agent's permission requests) while the app is closed.
const SHELL = "local-agent-v1";
const FILES = ["/", "/style.css", "/app.js", "/worklet.js", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== SHELL).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  e.respondWith(fetch(e.request).then((r) => {
    if (r.ok && FILES.includes(url.pathname)) {
      const copy = r.clone();
      caches.open(SHELL).then((c) => c.put(url.pathname, copy));
    }
    return r;
  }).catch(() => caches.match(FILES.includes(url.pathname) ? url.pathname : "/")));
});

self.addEventListener("push", (e) => {
  let m = {};
  try { m = e.data ? e.data.json() : {}; } catch (err) { m = { body: e.data && e.data.text() }; }
  const opts = { body: m.body || "", tag: m.tag || "agent", renotify: true, icon: "/icon-192.png",
                 badge: "/icon-192.png", data: m, vibrate: [120, 60, 120] };
  if (m.type === "approval") {
    opts.requireInteraction = true;
    opts.actions = [{ action: "yes", title: "Allow" }, { action: "no", title: "Deny" }];
  }
  e.waitUntil(self.registration.showNotification(m.title || "Local Agent", opts));
});

self.addEventListener("notificationclick", (e) => {
  const m = e.notification.data || {};
  e.notification.close();
  if (m.type === "approval" && (e.action === "yes" || e.action === "no")) {
    e.waitUntil(fetch("/api/approve", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: m.id, answer: e.action }) }));
    return;
  }
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
    for (const c of list) if ("focus" in c) return c.focus();
    return self.clients.openWindow("/");
  }));
});
