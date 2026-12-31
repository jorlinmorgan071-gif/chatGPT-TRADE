/*
 * Moneypulator service worker — offline APP SHELL only.
 *
 * Privacy rules (Mission 05 §5):
 * - /api/* and /health/* are NEVER cached: conversations, documents,
 *   account data and every other private response stays out of the SW
 *   cache entirely. Offline means the shell renders; data needs a
 *   connection, and the UI says so.
 * - Only same-origin static assets (the hashed /assets/ bundle, icons,
 *   the document shell) are cached.
 *
 * Update lifecycle: the version below is the cache identity. On activate,
 * every older cache is deleted. pwa.ts asks the waiting worker to
 * SKIP_WAITING only after the user clicks "reload" on the update banner —
 * never silently.
 */
const SW_VERSION = "morgaen-shell-v1";
const SHELL_CACHE = `${SW_VERSION}-shell`;
const ASSET_CACHE = `${SW_VERSION}-assets`;

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(["/", "/index.html"])),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(
        names.filter((n) => !n.startsWith(SW_VERSION)).map((n) => caches.delete(n)),
      );
      await self.clients.claim();
    })(),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  // NEVER touch private data: platform API + health probes pass through.
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/health")) return;

  // Navigations: network-first with the cached shell as the offline
  // fallback (the app then renders its own honest offline state).
  if (event.request.mode === "navigate") {
    event.respondWith(
      fetch(event.request)
        .then((response) => {
          const copy = response.clone();
          caches.open(SHELL_CACHE).then((cache) => cache.put("/", copy));
          return response;
        })
        .catch(() => caches.match("/").then((hit) => hit ?? caches.match("/index.html"))),
    );
    return;
  }

  // Static assets: cache-first (they are content-hashed; a new build means
  // new URLs, so a stale hit is impossible by construction).
  if (url.pathname.startsWith("/assets/") || url.pathname.startsWith("/icons/")) {
    event.respondWith(
      caches.match(event.request).then(
        (hit) =>
          hit ??
          fetch(event.request).then((response) => {
            const copy = response.clone();
            caches.open(ASSET_CACHE).then((cache) => cache.put(event.request, copy));
            return response;
          }),
      ),
    );
  }
});
