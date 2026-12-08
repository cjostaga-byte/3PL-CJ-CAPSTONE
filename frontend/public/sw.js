const CACHE_VERSION = /*__CACHE_VERSION__*/ 'dev';
const APP_CACHE = `manpolink-app-${CACHE_VERSION}`;
const MEDIA_CACHE = 'manpolink-media-v1';
const PRECACHE_URLS = /*__PRECACHE_URLS__*/ [];

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      if (Array.isArray(PRECACHE_URLS) && PRECACHE_URLS.length > 0) {
        const cache = await caches.open(APP_CACHE);
        await Promise.allSettled(
          PRECACHE_URLS.map((url) =>
            cache.add(new Request(url, { cache: 'reload' })).catch(() => undefined)
          )
        );
      }
      await self.skipWaiting();
    })()
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((key) => key.startsWith('manpolink-app-') && key !== APP_CACHE)
          .map((key) => caches.delete(key))
      );
      await self.clients.claim();
    })()
  );
});

function isMediaRequest(pathname) {
  return pathname.startsWith('/media/');
}

function isStaticAsset(pathname) {
  return (
    pathname.startsWith('/assets/') ||
    /\.(?:js|mjs|css|png|jpg|jpeg|webp|gif|svg|ico|woff2?|ttf|json)$/i.test(pathname)
  );
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  let url;
  try {
    url = new URL(request.url);
  } catch {
    return;
  }

  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/')) return;

  // Navigation requests (SPA routes): network-first, fallback to cached index.html
  if (request.mode === 'navigate') {
    event.respondWith(
      (async () => {
        try {
          const networkResponse = await fetch(request);
          if (networkResponse && networkResponse.ok) {
            const cache = await caches.open(APP_CACHE);
            cache.put('/index.html', networkResponse.clone()).catch(() => undefined);
          }
          return networkResponse;
        } catch {
          const cachedIndex =
            (await caches.match('/index.html')) || (await caches.match('/'));
          if (cachedIndex) return cachedIndex;
          return new Response('Offline — please open the app online once first.', {
            status: 503,
            headers: { 'Content-Type': 'text/plain; charset=utf-8' },
          });
        }
      })()
    );
    return;
  }

  // Media uploads/avatars: stale-while-revalidate / cache fallback
  if (isMediaRequest(url.pathname)) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(MEDIA_CACHE);
        const cached = await cache.match(request);
        try {
          const networkResponse = await fetch(request);
          if (networkResponse && networkResponse.ok) {
            cache.put(request, networkResponse.clone()).catch(() => undefined);
          }
          return networkResponse;
        } catch {
          if (cached) return cached;
          return new Response('', { status: 404 });
        }
      })()
    );
    return;
  }

  // In Vite dev mode, keep network-first with cache fallback so edits reflect immediately
  if (CACHE_VERSION === 'dev') {
    event.respondWith(
      (async () => {
        const cache = await caches.open(APP_CACHE);
        try {
          const networkResponse = await fetch(request);
          if (networkResponse && networkResponse.ok) {
            cache.put(request, networkResponse.clone()).catch(() => undefined);
          }
          return networkResponse;
        } catch {
          const cached = await cache.match(request);
          if (cached) return cached;
          throw new Error('Offline');
        }
      })()
    );
    return;
  }

  // Production static assets: cache-first, fallback to network and cache
  if (isStaticAsset(url.pathname)) {
    event.respondWith(
      (async () => {
        const cached = await caches.match(request);
        if (cached) return cached;
        const networkResponse = await fetch(request);
        if (networkResponse && networkResponse.ok) {
          const cache = await caches.open(APP_CACHE);
          cache.put(request, networkResponse.clone()).catch(() => undefined);
        }
        return networkResponse;
      })()
    );
  }
});
