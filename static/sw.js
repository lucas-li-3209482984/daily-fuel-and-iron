/* Minimal offline-friendly PWA service worker for Daily Fuel & Iron.
 * Network-first for /api/* and HTML; cache-first for versioned static shell assets.
 */
const CACHE_NAME = "dfi-shell-v4";
const SHELL_ASSETS = [
  "/",
  "/index.html",
  "/styles.css",
  "/diagrams.js",
  "/app.js",
  "/manifest.json",
  "/icon.svg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never cache dynamic API responses or mutable custom uploads
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/img/custom/")) {
    return;
  }

  // Network-first for HTML/CSS/JS so local updates appear immediately
  if (
    req.mode === "navigate" ||
    url.pathname.endsWith(".html") ||
    url.pathname.endsWith(".css") ||
    url.pathname.endsWith(".js")
  ) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, copy)).catch(() => {});
          }
          return res;
        })
        .catch(() =>
          caches.match(req).then((r) => {
            if (r) return r;
            if (req.mode === "navigate") return caches.match("/index.html");
            return Response.error();
          })
        )
    );
    return;
  }

  // Cache-first for static SVG/photo assets
  event.respondWith(
    caches.match(req).then((cached) => {
      if (cached) return cached;
      return fetch(req).then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, copy)).catch(() => {});
        }
        return res;
      });
    })
  );
});
