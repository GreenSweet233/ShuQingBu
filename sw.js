const CACHE = 'shuqingbu-v9';
const DATA_CACHE = 'shuqingbu-data-v2';
const CORE = [
  'index.html',
  'categories.html',
  'manifest.json',
  'assets/icons/icon-192.png',
  'assets/icons/icon-512.png',
  'src/css/style.css?v=9',
  'src/css/categories.css?v=5',
  'src/js/app.js?v=9',
  'src/js/categories.js?v=5'
];

self.addEventListener('install', (e) => {
  e.waitUntil(
    caches.open(CACHE).then(cache => cache.addAll(CORE)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE && k !== DATA_CACHE).map(k => caches.delete(k)))
    ).then(() => clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);

  // 数据文件：先给缓存（秒开），后台静默更新下一次生效
  if (url.pathname.endsWith('entries.json')) {
    e.respondWith(
      caches.open(DATA_CACHE).then(cache =>
        cache.match(e.request).then(cached => {
          const fresh = fetch(e.request)
            .then(res => { cache.put(e.request, res.clone()); return res; })
            .catch(() => cached);
          return cached || fresh;
        })
      )
    );
    return;
  }

  // 其余静态资源：忽略 ?v= 查询参数做匹配，避免版本号导致离线失效
  e.respondWith(
    caches.match(e.request, { ignoreSearch: true }).then(cached =>
      cached || fetch(e.request).catch(() => {
        if (e.request.mode === 'navigate') return caches.match('index.html', { ignoreSearch: true });
      })
    )
  );
});
