const CACHE_NAME = 'dictation-helper-v8';
const LOOKUP_CACHE_NAME = 'dictation-helper-lookup-v1';
const LOOKUP_CACHE_MAX = 200;

const CORE_ASSETS = [
  '/',
  '/index.html',
  '/manifest.webmanifest',
  '/icon-1024.png',
  '/icon-180.png',
  '/icon-192.png',
  '/icon-512.png',
  '/ciyu.json'
];

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    const failed = [];
    // Per-asset install: one missing icon must not silently leave the whole
    // offline cache empty.
    for (const asset of CORE_ASSETS) {
      try { await cache.add(asset); } catch (e) { failed.push(asset); }
    }
    if (failed.includes('/index.html')) {
      throw new Error('core asset missing: ' + failed.join(','));
    }
  })());
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(
      keys.map((k) => {
        if (k === CACHE_NAME || k === LOOKUP_CACHE_NAME) return Promise.resolve();
        return caches.delete(k);
      })
    ))
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);

  if (req.method !== 'GET') return;

  if (url.pathname === '/api/lookup') {
    event.respondWith((async () => {
      const cache = await caches.open(LOOKUP_CACHE_NAME);
      try {
        const resp = await fetch(req);
        if (!resp || !resp.ok) throw new Error('lookup bad status');
        // Only cache responses that actually carry a meaning. Error payloads
        // must never become "offline definitions".
        let valid = false;
        try {
          const probe = await resp.clone().json();
          // 服务端明确 no-cache（释义可能被修正）时不要离线固化旧值
          const cc = (resp.headers.get('Cache-Control') || '').toLowerCase();
          valid = !!(probe && typeof probe.meaning === 'string' && probe.meaning.trim())
                  && cc.indexOf('no-cache') < 0;
        } catch (e) {}
        if (valid) await cache.put(req, resp.clone());
        const keys = await cache.keys();
        if (keys.length > LOOKUP_CACHE_MAX) {
          const removeCount = keys.length - LOOKUP_CACHE_MAX;
          for (let i = 0; i < removeCount; i++) {
            await cache.delete(keys[i]);
          }
        }
        return resp;
      } catch (e) {
        const cached = await cache.match(req);
        if (cached) return cached;
        return new Response(JSON.stringify({ error: 'offline-unavailable' }), {
          status: 503,
          headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-cache' },
        });
      }
    })());
    return;
  }

  // TTS audio is never cached by the SW (the server handles caching).
  // Return an explicit error object offline instead of respondWith(undefined).
  if (url.pathname === '/api/tts') {
    event.respondWith(
      fetch(req).catch(() => new Response(
        JSON.stringify({ error: 'offline' }),
        { status: 503, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
      ))
    );
    return;
  }

  // Other APIs: network-first with cache fallback
  if (url.pathname.startsWith('/api/')) {
    event.respondWith(
      fetch(req).catch(async () => {
        const cached = await caches.match(req);
        if (cached) return cached;
        return new Response(
          JSON.stringify({ error: 'offline' }),
          { status: 503, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
        );
      })
    );
    return;
  }

  // HTML: network-first so UI/audio fixes reach existing users immediately
  if (req.mode === 'navigate' || url.pathname === '/' || url.pathname === '/index.html') {
    event.respondWith(
      fetch(req).then((resp) => {
        // 只有成功响应才进缓存：把一次 404/500 固化下来会让用户长期拿到错误页
        if (resp && resp.ok) {
          const cp = resp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put('/index.html', cp)).catch(() => {});
        }
        return resp;
      }).catch(() => caches.match(req).then((c) => c || caches.match('/index.html')))
    );
    return;
  }

  // 词语表会随教材调整而更新，不能用 cache-first 钉死
  if (url.pathname === '/ciyu.json') {
    event.respondWith(
      fetch(req).then((resp) => {
        if (resp && resp.ok) {
          const cp = resp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, cp)).catch(() => {});
        }
        return resp;
      }).catch(() => caches.match(req).then((c) => c || new Response(
        JSON.stringify({ meta: {}, books: {} }),
        { status: 200, headers: { 'Content-Type': 'application/json; charset=utf-8' } }
      )))
    );
    return;
  }

  // Static files: cache-first
  event.respondWith(
    caches.match(req).then((cached) => {
      if (cached) return cached;
      return fetch(req).then((resp) => {
        // 同上：错误响应不入缓存
        if (resp && resp.ok) {
          const cp = resp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, cp)).catch(() => {});
        }
        return resp;
      });
    }).catch(() => caches.match('/index.html'))
  );
});
