/*
 * The service worker (#133). Hand-written and tiny on purpose: it makes the app
 * installable and caches ONLY static, non-sensitive files (Vite's hashed /assets/*,
 * icons and the offline page). Navigations and every /api request always go to the
 * network and are never stored: customer data must not end up on a lost or shared
 * phone (GDPR).
 *
 * The build (vite.config.ts, `serviceWorker()`) writes dist/sw.js from this file,
 * replacing VERSION with a hash of the build and PRECACHE with the build's asset list,
 * so every deploy installs a new worker and the app offers "Uppdatera".
 */

const VERSION = '__CRM_SW_VERSION__';
const PRECACHE = /* __CRM_SW_PRECACHE__ */ [];

const STATIC_CACHE = `crm-static-${VERSION}`;
const OFFLINE_URL = '/offline.html';
const PRECACHED = new Set(PRECACHE);

self.addEventListener('install', (event) => {
  // No skipWaiting here: the page asks the user first ("En ny version finns").
  event.waitUntil(caches.open(STATIC_CACHE).then((cache) => cache.addAll(PRECACHE)));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== STATIC_CACHE).map((k) => caches.delete(k))),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('message', (event) => {
  const type = event.data && event.data.type;
  if (type === 'SKIP_WAITING') {
    self.skipWaiting();
  } else if (type === 'CLEAR_RUNTIME_CACHES') {
    // Sign-out and organization switch: drop every cache except the static one.
    event.waitUntil(
      caches
        .keys()
        .then((keys) =>
          Promise.all(keys.filter((k) => k !== STATIC_CACHE).map((k) => caches.delete(k))),
        ),
    );
  }
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // The API (OAuth callbacks included): network only, never cached.
  if (url.pathname.startsWith('/api/')) return;
  if (request.mode === 'navigate') {
    // Pages: network only; offline, the static offline page (never a cached page).
    event.respondWith(fetch(request).catch(() => caches.match(OFFLINE_URL)));
    return;
  }
  if (PRECACHED.has(url.pathname)) {
    event.respondWith(caches.match(url.pathname).then((hit) => hit || fetch(request)));
  }
  // Anything else: the browser's normal network handling.
});
