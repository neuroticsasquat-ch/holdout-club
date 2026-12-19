// Caches the app shell so it opens instantly and installs as a PWA.
// API calls always go to the network, so scores are never stale.
const CACHE = 'survive-v3';
const SHELL = ['/', '/static/styles.css', '/static/app.js', '/static/icon.svg', '/static/icon-192.png', '/static/icon-512.png', '/manifest.webmanifest'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  // Skip API calls and any URL with a query (email links carry one-time tokens that must not be cached).
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api/') || url.search) return;
  // Network first, falling back to cache when offline.
  e.respondWith(
    fetch(e.request).then(res => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(/^\/(g|join)\//.test(url.pathname) ? '/' : e.request, copy)); }
      return res;
    }).catch(() => caches.match(/^\/(g|join)\//.test(url.pathname) ? '/' : e.request))
  );
});
