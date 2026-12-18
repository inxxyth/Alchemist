/* Alan workspace shell — offline cache only. Never cache /api or auth responses. */
const CACHE_PREFIX = "alan-app-shell-";
const CACHE_VERSION = "v1";
const SHELL_CACHE = CACHE_PREFIX + CACHE_VERSION;
const SHELL_URL = "./enterprise-app.html";
const SHELL_ASSETS = [SHELL_URL, "./manifest.webmanifest", "./icon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith(CACHE_PREFIX) && key !== SHELL_CACHE)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

function isApiRequest(url) {
  const segments = url.pathname.split("/").filter(Boolean);
  return segments.some((segment) => segment.toLowerCase() === "api");
}

function isCacheableResponse(response) {
  return Boolean(
    response && response.ok && response.type === "basic" && !response.redirected,
  );
}

function cacheResponse(cacheKey, response) {
  if (!isCacheableResponse(response)) return;
  const copy = response.clone();
  caches
    .open(SHELL_CACHE)
    .then((cache) => cache.put(cacheKey, copy))
    .catch(() => {});
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  let url;
  try {
    url = new URL(request.url);
  } catch {
    return;
  }
  if (url.origin !== self.location.origin) return;

  // API and auth calls always go straight to the network and are never cached.
  if (isApiRequest(url)) return;

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (isCacheableResponse(response)) cacheResponse(SHELL_URL, response);
          return response;
        })
        .catch(async () => {
          const cache = await caches.open(SHELL_CACHE);
          const cached =
            (await cache.match(SHELL_URL)) || (await cache.match(request));
          return cached || Response.error();
        }),
    );
    return;
  }

  event.respondWith(
    caches.match(request).then((cached) => {
      if (cached) return cached;
      return fetch(request).then((response) => {
        cacheResponse(request, response);
        return response;
      });
    }),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});
