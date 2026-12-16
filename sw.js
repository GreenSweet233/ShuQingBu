const CACHE = 'shuqingbu-v27';
const DATA_CACHE = 'shuqingbu-data-v3';
const CORE = [
  'index.html',
  'categories.html',
  'sentiment.html',
  'zettel.html',
  'manifest.json',
  'assets/icons/icon-192.png',
  'assets/icons/icon-512.png',
  'src/css/fonts.css?v=1',
  'src/css/icons.css?v=1',
  'src/css/style.css?v=16',
  'src/css/categories.css?v=10',
  'src/css/zettel.css?v=6',
  'src/js/app.js?v=17',
  'src/js/categories.js?v=6',
  'src/js/zettel.js?v=10',
  'src/css/sentiment.css?v=6',
  'src/js/sentiment.js?v=2',
  /* 只预缓存默认字体（黑体）。宋体、楷体在用户切换时按需下载并缓存，
     不切就不用付这 2.7MB 的流量。 */
  'assets/fonts/noto-sans-sc.woff2'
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
  if (url.pathname.endsWith('entries.json') || url.pathname.endsWith('sentiment.json')) {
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

  // 字体：缓存优先，取到后回填，保证离线也能用用户选过的那一套
  if (url.pathname.includes('/assets/fonts/')) {
    e.respondWith(
      caches.match(e.request, { ignoreSearch: true }).then(cached => {
        if (cached) return cached;
        return fetch(e.request).then(res => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => {});
          }
          return res;
        });
      })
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
