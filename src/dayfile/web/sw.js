// dayfile service worker (M18). Served at /sw.js; the server fills in the three constants.
// It stores only public files: the stylesheet, scripts, fonts, icons and the offline page.
// Pages that depend on a session are never stored, so one person's log never outlives
// their session in this browser's cache.
const VERSION = "__VERSION__";
const PRECACHE = __PRECACHE__;
const CACHEABLE = __CACHEABLE__;

const CACHE = "dayfile-" + VERSION;
const cacheable = CACHEABLE.map((p) => new RegExp("^(?:" + p + ")$"));

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (cacheable.some((p) => p.test(url.pathname))) {
    event.respondWith(
      caches.match(request).then((hit) => hit || fetch(request).then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((c) => c.put(request, copy));
        }
        return response;
      }))
    );
    return;
  }
  if (request.mode === "navigate") {
    // Network only: a failed navigation gets the offline page, never a stored copy of a page.
    event.respondWith(fetch(request).catch(() => caches.match("/offline")));
  }
});
