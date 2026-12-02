/* Beni Local service worker.
 *
 * Generated at build time from app/web/src/sw/sw-template.js (vite.config.ts, plugin
 * "beni-service-worker"): the precache list and version are injected.
 *
 * Rules:
 *  - The app shell (index.html, hashed JS/CSS, icons, manifest, offline page) is precached.
 *  - Anything under <scope>/api is NEVER cached: the worker does not even call respondWith(), so
 *    the browser goes straight to the network (REST, the WebSocket and the debug bundle).
 *  - Navigations are network-first (so nginx/Authelia redirects still work), falling back to the
 *    cached shell, then to offline.html.
 *  - A new version waits until the page asks it to take over (update toast in the app).
 */
const VERSION = '__SW_VERSION__';
const CACHE = 'beni-shell-' + VERSION;
const PRECACHE = self.__PRECACHE__;
const SCOPE = new URL(self.registration.scope);
const API_PREFIX = new URL('api', SCOPE).pathname; // "/api" when deployed at the root
const SHELL_URL = new URL('index.html', SCOPE).href;
const OFFLINE_URL = new URL('offline.html', SCOPE).href;
const NAV_TIMEOUT_MS = 4000;

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE);
      await cache.addAll(PRECACHE.map((p) => new Request(new URL(p, SCOPE).href, { cache: 'reload' })));
    })(),
  );
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') self.skipWaiting();
  if (event.data && event.data.type === 'GET_VERSION' && event.source) {
    event.source.postMessage({ type: 'SW_VERSION', version: VERSION });
  }
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) {
        if (key.startsWith('beni-shell-') && key !== CACHE) await caches.delete(key);
      }
      await self.clients.claim();
    })(),
  );
});

function isApi(url) {
  return url.pathname === API_PREFIX || url.pathname.startsWith(API_PREFIX + '/');
}

async function navigate(request) {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), NAV_TIMEOUT_MS);
    const response = await fetch(request, { signal: controller.signal });
    clearTimeout(timer);
    return response;
  } catch {
    const cache = await caches.open(CACHE);
    return (
      (await cache.match(SHELL_URL)) ||
      (await cache.match(OFFLINE_URL)) ||
      new Response('Beni Local is offline.', { status: 503, headers: { 'Content-Type': 'text/plain' } })
    );
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(CACHE);
  const hit = await cache.match(request, { ignoreSearch: false });
  if (hit) return hit;
  try {
    const response = await fetch(request);
    // only the app's own files, never a redirected answer (a login page in place of an asset)
    if (response.ok && response.type === 'basic' && !response.redirected) cache.put(request, response.clone());
    return response;
  } catch (err) {
    const fallback = await cache.match(request, { ignoreSearch: true });
    if (fallback) return fallback;
    throw err;
  }
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (isApi(url)) return; // network only, never cached
  if (url.pathname.startsWith(new URL('go2rtc/', SCOPE).pathname)) return; // go2rtc player: always fresh
  if (url.pathname.startsWith('/authelia')) return; // the login portal and its API: never cached (stale login state)
  if (url.pathname.endsWith('/sw.js')) return;
  if (request.mode === 'navigate') {
    event.respondWith(navigate(request));
    return;
  }
  event.respondWith(cacheFirst(request));
});
