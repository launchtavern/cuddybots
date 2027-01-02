/* Cuddybots v2.1.4 - Safe Network-First Service Worker (allowlisted shell assets only) */
const CACHE_NAME = "cuddybots-shell-v214";
const SHELL_ASSETS = [
  "/",
  "/styles.css?v=214",
  "/app.js?v=214",
  "/manifest.json",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/apple-touch-icon.png",
  "/icons/icon-maskable-512.png",
  "/icons/favicon.svg",
  "/icons/favicon-32.png",
  "/icons/favicon.ico"
];
const ALLOWED_SHELL_KEYS = new Set(SHELL_ASSETS);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // NEVER cache API, auth, preview, or any pairing/query-string URL
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/preview")) return;
  if (url.search && !ALLOWED_SHELL_KEYS.has(url.pathname + url.search)) return;
  const key = url.pathname + url.search;
  if (!ALLOWED_SHELL_KEYS.has(key)) return;

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res && res.status === 200 && res.type === "basic") {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(req, copy)).catch(() => {});
        }
        return res;
      })
      .catch(() => caches.match(req))
  );
});
