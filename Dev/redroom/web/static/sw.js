/* @module: redroom.web.static.sw
 * @purpose: Redroom Sister-App PWA Service Worker (Network-First Shell, Zero API Caching)
 * @depends-on: index.html, manifest.webmanifest
 * @exports: ServiceWorkerGlobalScope
 */
const CACHE_NAME = "redroom-shell-v0.3.0-alpha.1";
const SHELL_ASSETS = [
  "./",
  "./favicon.ico",
  "./static/styles.css",
  "./static/shell-parity.css",
  "./static/subpath-base.js",
  "./static/app.js",
  "./static/shell-parity.js",
  "./static/library-parity.js",
  "./static/icons/logo-96.png",
  "./static/icons/icon-192.png",
  "./static/icons/icon-512.png",
  "./manifest.webmanifest"
];

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => {})
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim()).catch(() => {})
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (/\/api\//.test(url.pathname)) return;

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res && res.status === 200) {
          const clone = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, clone)).catch(() => {});
        }
        return res;
      })
      .catch(() => caches.match(req).then((cached) => cached || caches.match("./")))
  );
});
