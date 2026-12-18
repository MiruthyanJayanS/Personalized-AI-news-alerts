// Installable, offline-ready app. Network-first service worker: always asks GitHub for the newest page (bypassing the
// browser's 10-minute cache) and falls back to the last copy only when offline.
const CACHE = 'daily-gradient-v4';
self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(caches.open(CACHE).then(c => Promise.all(['./', 'index.html', 'manifest.json', 'icon.svg', 'items.json', 'status.json', 'picks.json'].map(u => c.add(u).catch(() => {}))))));   // one missing file never blocks install });
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET' || new URL(e.request.url).origin !== location.origin) return;
  const key = e.request.url.split('?')[0];
  e.respondWith(fetch(e.request, {cache: 'no-cache'}).then(r => {
    const copy = r.clone(); caches.open(CACHE).then(c => c.put(key, copy)); return r;
  }).catch(() => caches.match(key)));
});
