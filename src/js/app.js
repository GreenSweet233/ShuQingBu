const DB_NAME = 'shuqingbu';
const DB_VER = 1;

let entries = [];
let currentIndex = 0;
let currentFiltered = [];
let currentCategory = '';
let favFilter = false;
let excerptFilter = false;
let isListView = false;
let autoListed = false;
let favorites = new Set();
let keepReadingPosition = false;
let searchQuery = '';
let catNames = [];
let animEnabled = true;
let db = null;
const IS_EMBED = document.documentElement.classList.contains('embed');
let embedCanvasIds = new Set();

const HTML_ESCAPE_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
function escHtml(s) {
  return String(s).replace(/[&<>"']/g, c => HTML_ESCAPE_MAP[c]);
}

function $(id) { return document.getElementById(id); }

/* ================= IndexedDB ================= */
function openDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VER);
    req.onupgradeneeded = (e) => {
      const d = e.target.result;
      if (!d.objectStoreNames.contains('favorites')) d.createObjectStore('favorites', { keyPath: 'id' });
    };
    req.onsuccess = (e) => resolve(e.target.result);
    req.onerror = () => reject(req.error);
  });
}

function loadFavorites() {
  return new Promise((resolve, reject) => {
    const req = db.transaction('favorites', 'readonly').objectStore('favorites').getAll();
    req.onsuccess = () => { favorites = new Set(req.result.map(r => r.id)); resolve(); };
    req.onerror = () => reject(req.error);
  });
}

function toggleFavorite(id) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction('favorites', 'readwrite');
    const store = tx.objectStore('favorites');
    if (favorites.has(id)) {
      store.delete(id);
      favorites.delete(id);
    } else {
      store.put({ id });
      favorites.add(id);
    }
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

/* ================= 阅读位置 ================= */
function saveReadingPosition() {
  if (!keepReadingPosition) return;
  const entry = currentFiltered[currentIndex];
  localStorage.setItem('shuqingbu-position', JSON.stringify({
    entryId: entry ? entry.id : null,
    category: currentCategory,
    view: isListView ? 'list' : 'card',
    favFilter,
    excerptFilter,
    timestamp: Date.now()
  }));
}

function loadReadingPosition() {
  try { return JSON.parse(localStorage.getItem('shuqingbu-position') || 'null'); }
  catch { return null; }
}

function toggleKeepPosition() {
  keepReadingPosition = !keepReadingPosition;
  localStorage.setItem('shuqingbu-keep-position', keepReadingPosition ? 'true' : 'false');
  updateKeepPositionUI();
  showToast(keepReadingPosition ? '已开启阅读位置记忆' : '已关闭阅读位置记忆');
}

function updateKeepPositionUI() {
  const toggle = $('keepPositionToggle');
  const status = $('keepPositionStatus');
  if (toggle) toggle.classList.toggle('active', keepReadingPosition);
  if (status) status.textContent = keepReadingPosition ? '开启' : '关闭';
}

function initKeepPosition() {
  keepReadingPosition = localStorage.getItem('shuqingbu-keep-position') !== 'false';
  updateKeepPositionUI();
}

/* ================= 主题 ================= */
function initTheme() {
  const isLight = localStorage.getItem('theme') === 'light';
  document.documentElement.classList.toggle('light', isLight);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = isLight ? '#ffffff' : '#0d0d0d';
  updateThemeUI();
}

function updateThemeUI() {
  const isLight = document.documentElement.classList.contains('light');
  const toggle = $('themeToggle');
  const status = $('themeStatus');
  if (toggle) toggle.classList.toggle('active', !isLight);
  if (status) status.textContent = isLight ? '关闭' : '开启';
}

function toggleTheme() {
  const isLight = document.documentElement.classList.toggle('light');
  localStorage.setItem('theme', isLight ? 'light' : 'dark');
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = isLight ? '#ffffff' : '#0d0d0d';
  updateThemeUI();
}

/* ================= 翻页动画开关 ================= */
function initAnim() {
  const saved = localStorage.getItem('shuqingbu-anim');
  if (saved !== null) {
    animEnabled = saved === 'true';
  } else if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    animEnabled = false;
  }
  updateAnimUI();
}

function updateAnimUI() {
  const t = $('animToggle');
  const s = $('animStatus');
  if (t) t.classList.toggle('active', animEnabled);
  if (s) s.textContent = animEnabled ? '开启' : '关闭';
}

function toggleAnim() {
  animEnabled = !animEnabled;
  localStorage.setItem('shuqingbu-anim', animEnabled ? 'true' : 'false');
  updateAnimUI();
  showToast(animEnabled ? '已开启翻页动画' : '已关闭翻页动画');
}


/* ================= 字体 ================= */
const FONT_CLASSES = ['font-sans', 'font-serif', 'font-kai', 'font-system'];
let currentFont = 'sans';

function initFont() {
  const saved = localStorage.getItem('shuqingbu-font');
  currentFont = ['sans', 'serif', 'kai', 'system'].includes(saved) ? saved : 'sans';
  applyFontClass();
  updateFontUI();
}

function applyFontClass() {
  FONT_CLASSES.forEach(c => document.documentElement.classList.remove(c));
  document.documentElement.classList.add('font-' + currentFont);
}

function updateFontUI() {
  document.querySelectorAll('#segFont [data-f]').forEach(b => {
    b.classList.toggle('on', b.dataset.f === currentFont);
  });
  const preview = $('fontPreview');
  if (preview) preview.style.fontFamily = fontStackOf(currentFont);
}

function fontStackOf(key) {
  switch (key) {
    case 'serif': return '"Noto Serif SC", "SimSun", "宋体", serif';
    case 'kai': return '"LXGW WenKai", "KaiTi", "楷体", serif';
    case 'system': return '"SimSun", "宋体", "STSong", serif';
    default: return '"Noto Sans SC", "Microsoft YaHei", sans-serif';
  }
}

function setFont(key) {
  if (!['sans', 'serif', 'kai', 'system'].includes(key)) return;
  currentFont = key;
  localStorage.setItem('shuqingbu-font', key);
  applyFontClass();
  updateFontUI();
  showToast(FONT_LABEL[key] + '字体');
}

const FONT_LABEL = { sans: '黑体（思源黑体）', serif: '宋体（思源宋体）', kai: '楷体（霞鹜文楷）', system: '系统宋体' };


/* ================= 筛选 ================= */
function hasFilters() {
  return !!(currentCategory || favFilter || excerptFilter || searchQuery.trim());
}

function computeFiltered() {
  const q = searchQuery.trim().toLowerCase();
  currentFiltered = entries.filter(e => {
    if (currentCategory && !e.categories.includes(currentCategory)) return false;
    if (favFilter && !favorites.has(e.id)) return false;
    if (excerptFilter && !e.is_excerpt) return false;
    if (q && !e.content.toLowerCase().includes(q)) return false;
    return true;
  });
}

function applyFilters() {
  computeFiltered();
  currentIndex = 0;
  render();
  renderCond();
}

function clearFilters() {
  currentCategory = '';
  favFilter = false;
  excerptFilter = false;
  searchQuery = '';
  autoListed = false;
  const input = $('searchInput');
  if (input) input.value = '';
  applyFilters();
}

function renderCond() {
  const cond = $('cond');
  if (!cond) return;
  cond.innerHTML = '';

  const active = hasFilters();
  cond.hidden = !active;
  if (!active) return;

  const add = (label, onClear) => {
    const b = document.createElement('button');
    b.className = 'cond-chip';
    b.innerHTML = '<span>' + escHtml(label) + '</span><span class="x">×</span>';
    b.onclick = onClear;
    cond.appendChild(b);
  };

  if (currentCategory) add(currentCategory, () => { currentCategory = ''; applyFilters(); });
  if (favFilter) add('只看收集', () => { favFilter = false; applyFilters(); });
  if (excerptFilter) add('只看摘录', () => { excerptFilter = false; applyFilters(); });
  if (searchQuery.trim()) add('“' + searchQuery.trim() + '”', () => {
    searchQuery = '';
    autoListed = false;
    $('searchInput').value = '';
    if (isListView) { isListView = false; }
    applyFilters();
  });

  const cnt = document.createElement('span');
  cnt.className = 'cnt';
  cnt.textContent = currentFiltered.length + ' / ' + entries.length;
  cond.appendChild(cnt);

  const clr = document.createElement('button');
  clr.className = 'clear';
  clr.textContent = '清空';
  clr.onclick = clearFilters;
  cond.appendChild(clr);
}

function buildCatGrid() {
  const grid = $('catGrid');
  if (!grid) return;
  grid.innerHTML = '';

  const all = document.createElement('button');
  all.className = 'cat-cell';
  all.dataset.cat = '';
  all.innerHTML = '<span>全部</span><span class="n">' + entries.length + '</span>';
  all.onclick = () => { currentCategory = ''; applyFilters(); };
  grid.appendChild(all);

  const names = Array.from(new Set(entries.flatMap(e => e.categories)))
    .sort((a, b) => {
      const ca = entries.filter(e => e.categories.includes(a)).length;
      const cb = entries.filter(e => e.categories.includes(b)).length;
      return cb - ca;
    });
  catNames = names;

  names.forEach(c => {
    const n = entries.filter(e => e.categories.includes(c)).length;
    const b = document.createElement('button');
    b.className = 'cat-cell';
    b.dataset.cat = c;
    b.innerHTML = '<span>' + escHtml(c) + '</span><span class="n">' + n + '</span>';
    b.onclick = () => { currentCategory = c; applyFilters(); saveReadingPosition(); };
    grid.appendChild(b);
  });

  grid.classList.add('collapsed');
  const more = $('moreCats');
  if (more) more.textContent = '展开全部 ' + names.length + ' 个分类';
}

function syncSheet() {
  const filterBtn = $('filterBtn');
  if (filterBtn) filterBtn.classList.toggle('on', hasFilters());

  document.querySelectorAll('#catGrid .cat-cell').forEach(b => {
    b.classList.toggle('on', (b.dataset.cat || '') === currentCategory);
  });

  const segAll = document.querySelector('#segType [data-t="all"]');
  const segExc = document.querySelector('#segType [data-t="exc"]');
  if (segAll) segAll.classList.toggle('on', !excerptFilter);
  if (segExc) segExc.classList.toggle('on', excerptFilter);

  const favTg = $('favTg');
  if (favTg) favTg.classList.toggle('active', favFilter);

  updateAnimUI();
  updateFontUI();

  const viewTg = $('viewTg');
  if (viewTg) viewTg.classList.toggle('active', isListView);

  const sheetCount = $('sheetCount');
  if (sheetCount) sheetCount.textContent = currentFiltered.length + ' / ' + entries.length;
}

/* ================= 渲染 ================= */
function render() {
  const card = $('cardView');
  const list = $('listView');

  if (isListView) {
    card.style.display = 'none';
    list.style.display = 'flex';
    renderList();
  } else {
    card.style.display = 'flex';
    list.style.display = 'none';
    renderEntry(currentFiltered[currentIndex]);
    card.scrollTop = 0;
  }

  updateFavBtn();
  syncSheet();
  syncReadingToHost();
  updateEmbedAddBtn();
}

function renderEntry(entry) {
  const empty = $('emptyState');
  const content = $('entryContent');
  const meta = $('entryMeta');

  if (!entry) {
    empty.style.display = 'flex';
    empty.textContent = hasFilters() ? '没有匹配的条目' : '点击下方「随机」开始阅读';
    content.textContent = '';
    meta.innerHTML = '';
    return;
  }
  empty.style.display = 'none';

  content.innerHTML = '<div class="entry-num">#' + entry.id + '（' + (currentIndex + 1) + '/' + currentFiltered.length + '）</div>' + escHtml(entry.content);

  let html = '';
  if (entry.date) html += '<span class="date">' + escHtml(entry.date) + '</span>';
  if (entry.is_excerpt) html += '<span class="tag excerpt">摘录</span>';
  entry.categories.forEach(c => { html += '<span class="tag">' + escHtml(c) + '</span>'; });
  meta.innerHTML = html;
}

function updateFavBtn() {
  const btn = $('favBtn');
  if (!btn) return;
  const entry = currentFiltered[currentIndex];
  const on = entry && favorites.has(entry.id);
  const label = $('favLabel');
  if (label) label.textContent = on ? '已收集' : '收集';
  const use = btn.querySelector('use');
  if (use) use.setAttribute('href', on ? '#i-star-fill' : '#i-star');
  btn.className = on ? 'action-btn faved' : 'action-btn';
}

function renderList() {
  const box = $('listView');
  box.innerHTML = currentFiltered.map((e, i) => {
    const cats = e.categories.map(c => '<span>' + escHtml(c) + '</span>').join('');
    const faved = favorites.has(e.id);
    const excerpt = e.is_excerpt ? ' · 摘录' : '';
    const text = e.content.length > 100 ? e.content.slice(0, 100) + '…' : e.content;
    const active = i === currentIndex ? ' active' : '';
    return '<div class="list-item' + active + '" data-idx="' + i + '">' +
      '<div class="item-date">#' + e.id + ' · ' + (e.date || '无日期') + excerpt + '</div>' +
      '<div>' + escHtml(text) + '</div>' +
      '<div class="item-cats">' + cats + '</div>' +
      '<span class="item-fav' + (faved ? ' on' : '') + '" data-fav="' + e.id + '">' +
        '<svg class="ico xs" aria-hidden="true"><use href="' + (faved ? '#i-star-fill' : '#i-star') + '"/></svg>' +
        '<span>' + (faved ? '已收集' : '收') + '</span></span>' +
      '</div>';
  }).join('');

  const active = box.querySelector('.list-item.active');
  if (active) active.scrollIntoView({ block: 'nearest' });
}

/* 翻页：带「翻书」动画，可在设置里关掉 */
function step(delta) {
  if (!currentFiltered.length) return;
  const next = (currentIndex + delta + currentFiltered.length) % currentFiltered.length;
  const card = $('cardView');
  if (animEnabled && !isListView && card.scrollTop < 8) {
    flipTo(next, delta);
  } else {
    currentIndex = next;
    render();
    saveReadingPosition();
  }
}

function flipTo(next, delta) {
  const wrap = $('pageWrap');
  const page = $('entryPage');
  if (!wrap || !page) { currentIndex = next; render(); saveReadingPosition(); return; }

  const ghost = page.cloneNode(true);
  ghost.removeAttribute('id');
  ghost.className = 'page ghost';
  ghost.querySelectorAll('[id]').forEach(n => n.removeAttribute('id'));
  wrap.appendChild(ghost);

  currentIndex = next;
  renderEntry(currentFiltered[currentIndex]);
  updateFavBtn();
  syncSheet();
  syncReadingToHost();
  updateEmbedAddBtn();
  $('cardView').scrollTop = 0;

  /* delta > 0（下一条）时旧页向左退场，新页从右侧进 */
  const out = delta > 0 ? -1 : 1;
  const D = 200;
  const ease = 'cubic-bezier(.22,.75,.25,1)';

  if (ghost.animate) {
    ghost.animate([
      { offset: 0, transform: 'perspective(900px) translateX(0) rotateY(0deg)', opacity: 1 },
      { offset: .62, transform: 'perspective(900px) translateX(' + (out * 17) + '%) rotateY(' + (-out * 5) + 'deg)', opacity: 0 },
      { offset: 1, transform: 'perspective(900px) translateX(' + (out * 26) + '%) rotateY(' + (-out * 7) + 'deg)', opacity: 0 }
    ], { duration: D, easing: ease, fill: 'forwards' });

    page.animate([
      { offset: 0, transform: 'perspective(900px) translateX(' + (-out * 22) + '%) rotateY(' + (out * 6) + 'deg)', opacity: 0 },
      { offset: 1, transform: 'perspective(900px) translateX(0) rotateY(0deg)', opacity: 1 }
    ], { duration: D + 30, delay: 25, easing: ease, fill: 'backwards' });
  }

  setTimeout(() => ghost.remove(), D + 90);
  saveReadingPosition();
}

function randomEntry() {
  if (!currentFiltered.length) { showToast('没有匹配的条目'); return; }
  currentIndex = Math.floor(Math.random() * currentFiltered.length);
  render();
  saveReadingPosition();
}

function jumpTo(id) {
  let idx = currentFiltered.findIndex(e => e.id === id);
  if (idx < 0) {
    currentCategory = '';
    favFilter = false;
    excerptFilter = false;
    searchQuery = '';
    isListView = false;
    autoListed = false;
    computeFiltered();
    idx = currentFiltered.findIndex(e => e.id === id);
  }
  if (idx < 0) return false;
  currentIndex = idx;
  renderCond();
  render();
  saveReadingPosition();
  return true;
}

/* ================= 收藏迁移 ================= */
async function exportFavorites() {
  const ids = Array.from(favorites);
  if (!ids.length) { showToast('没有收集的条目'); return; }
  try {
    await navigator.clipboard.writeText(ids.join(','));
    showToast('已复制 ' + ids.length + ' 个收集 ID');
  } catch {
    showToast('复制失败，请检查浏览器权限');
  }
}

async function importFavorites() {
  if (!db) { showToast('收藏功能不可用'); return; }
  const input = prompt('粘贴收集 ID，用逗号分隔，例如： 1,5,23,42');
  if (!input) return;
  const ids = input.split(',').map(s => parseInt(s.trim(), 10)).filter(n => !isNaN(n));
  if (!ids.length) { showToast('未识别到有效 ID'); return; }

  const tx = db.transaction('favorites', 'readwrite');
  const store = tx.objectStore('favorites');
  ids.forEach(id => store.put({ id }));
  await new Promise((resolve, reject) => {
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
  ids.forEach(id => favorites.add(id));
  showToast('导入了 ' + ids.length + ' 个收集');
  applyFilters();
}

/* ================= Toast ================= */
function showToast(msg) {
  const el = $('toast');
  if (!el) return;
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.remove('show'), 2000);
}

/* ================= 嵌入阅读窗（zettel 右侧的 iframe） =================
   用 postMessage 和宿主页联通：阅读页翻到哪条 → 告诉画布高亮；
   画布选中卡片 → 让阅读页翻到那一条；阅读页「放到画布」→ 让画布添加卡片。 */
function postToHost(msg) {
  if (!IS_EMBED || window.parent === window) return;
  const origin = location.origin === 'null' ? '*' : location.origin;
  try {
    window.parent.postMessage(Object.assign({ source: 'shuqingbu-reader' }, msg), origin);
  } catch (err) { /* 忽略 */ }
}

function syncReadingToHost() {
  if (!IS_EMBED) return;
  const entry = currentFiltered[currentIndex];
  postToHost({ type: 'entry', entryId: entry ? entry.id : null });
}

function updateEmbedAddBtn() {
  if (!IS_EMBED) return;
  const btn = $('embedAddBtn');
  if (!btn) return;
  const entry = currentFiltered[currentIndex];
  const on = !!(entry && embedCanvasIds.has(entry.id));
  const label = $('embedAddLabel');
  if (label) label.textContent = on ? '已在画布' : '放到画布';
  btn.classList.toggle('on', on);
  btn.disabled = !entry;
  btn.title = !entry
    ? '当前没有条目'
    : (on ? '已在画布上，点击定位到卡片' : '把当前条目放到左侧画布');
}

/* 让阅读窗立刻显示指定条目（从画布点了某张卡） */
function showEntryFromCard(entryId) {
  if (!isFinite(entryId)) return false;
  const cur = currentFiltered[currentIndex];
  if (cur && cur.id === entryId && !isListView) {
    syncReadingToHost();
    return true;
  }
  const ok = jumpTo(entryId);
  if (!ok) {
    postToHost({ type: 'entry-missing', entryId: entryId });
    return false;
  }
  if (isListView) {
    isListView = false;
    autoListed = false;
    render();
  }
  const input = $('searchInput');
  if (input && !searchQuery.trim() && input.value) input.value = '';
  syncReadingToHost();
  saveReadingPosition();
  return true;
}

function onHostMessage(e) {
  if (!IS_EMBED || e.source !== window.parent) return;
  if (e.origin !== location.origin && e.origin !== 'null') return;
  const d = e.data;
  if (!d || typeof d !== 'object' || d.source !== 'shuqingbu-zettel') return;
  if (d.type === 'canvas' && Array.isArray(d.entryIds)) {
    embedCanvasIds = new Set(d.entryIds.map(Number));
    updateEmbedAddBtn();
  } else if (d.type === 'show-entry') {
    showEntryFromCard(Number(d.entryId));
  }
}

/* ================= 嵌入时：在阅读窗里按住中键拖动，也平移左侧卡片画布的镜头 =================
   中键在阅读窗（iframe）里按下时，由这里捕获取代浏览器自动滚动，
   把屏幕坐标发给宿主页；宿主页按位移量改 state.view，拖动跨出阅读窗也能继续。 */
function bindHostPan() {
  if (!IS_EMBED) return;
  let pan = null;

  function endPan(e) {
    if (!pan) return;
    if (e && e.pointerId !== undefined && e.pointerId !== pan.pointerId) return;
    const pid = pan.pointerId;
    pan = null;
    document.documentElement.classList.remove('embed-panning');
    try {
      if (document.documentElement.hasPointerCapture(pid)) document.documentElement.releasePointerCapture(pid);
    } catch (err) { /* 忽略 */ }
    postToHost({ type: 'pan-end' });
  }

  window.addEventListener('pointerdown', (e) => {
    if (e.pointerType !== 'mouse' || e.button !== 1) return;
    e.preventDefault();
    if (pan) endPan();
    pan = { pointerId: e.pointerId, screenX: e.screenX, screenY: e.screenY };
    document.documentElement.classList.add('embed-panning');
    try { document.documentElement.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }
    postToHost({ type: 'pan-start', screenX: e.screenX, screenY: e.screenY });
  }, true);

  window.addEventListener('pointermove', (e) => {
    if (!pan || e.pointerId !== pan.pointerId) return;
    e.preventDefault();
    postToHost({ type: 'pan-move', screenX: e.screenX, screenY: e.screenY });
  }, true);

  window.addEventListener('pointerup', (e) => { if (pan && e.pointerId === pan.pointerId) endPan(e); }, true);
  window.addEventListener('pointercancel', (e) => { if (pan) endPan(e); }, true);
  window.addEventListener('blur', () => { if (pan) endPan(); });
  window.addEventListener('mousedown', (e) => { if (e.button === 1) e.preventDefault(); }, true);
  window.addEventListener('auxclick', (e) => { if (e.button === 1) e.preventDefault(); }, true);
}


/* ================= 抽屉 ================= */
function openSheet() {
  const grid = $('catGrid');
  const active = grid ? grid.querySelector('.cat-cell.on') : null;
  if (active && active.offsetParent === null) expandCats(true);
  $('sheet').classList.add('show');
  $('mask').classList.add('show');
  syncSheet();
}

function expandCats(expand) {
  const grid = $('catGrid');
  const more = $('moreCats');
  if (!grid || !more) return;
  grid.classList.toggle('collapsed', !expand);
  more.textContent = expand ? '收起' : '展开全部 ' + catNames.length + ' 个分类';
}

function closeSheet() {
  $('sheet').classList.remove('show');
  $('mask').classList.remove('show');
}

/* ================= 事件 ================= */
function bindEvents() {
  $('filterBtn').onclick = openSheet;
  $('closeSheetBtn').onclick = closeSheet;
  $('doneBtn').onclick = closeSheet;
  $('mask').onclick = closeSheet;

  $('prevBtn').onclick = () => step(-1);
  $('nextBtn').onclick = () => step(1);
  $('randomBtn').onclick = randomEntry;

  $('favBtn').onclick = async () => {
    const entry = currentFiltered[currentIndex];
    if (!entry) return;
    if (!db) { showToast('收藏功能不可用'); return; }
    await toggleFavorite(entry.id);
    render();
    showToast(favorites.has(entry.id) ? '已收集' : '已取消收集');
  };

  $('favRow').onclick = () => { favFilter = !favFilter; applyFilters(); saveReadingPosition(); };
  $('viewRow').onclick = () => {
    isListView = !isListView;
    autoListed = false;
    render();
    saveReadingPosition();
  };
  $('themeItem').onclick = toggleTheme;
  $('animItem').onclick = toggleAnim;
  $('keepPositionItem').onclick = toggleKeepPosition;

  document.querySelectorAll('#segFont [data-f]').forEach(b => {
    b.onclick = () => setFont(b.dataset.f);
  });

  document.querySelector('#segType [data-t="all"]').onclick = () => { excerptFilter = false; applyFilters(); saveReadingPosition(); };
  document.querySelector('#segType [data-t="exc"]').onclick = () => { excerptFilter = true; applyFilters(); saveReadingPosition(); };

  $('clearAllBtn').onclick = clearFilters;

  $('moreCats').onclick = () => {
    expandCats($('catGrid').classList.contains('collapsed'));
  };

  $('catPageRow').onclick = () => { window.location.href = 'categories.html'; };
  $('zettelRow').onclick = () => {
    const cur = currentFiltered[currentIndex];
    window.location.href = 'zettel.html' + (cur ? '?entry=' + cur.id + '&reader=1' : '');
  };
  $('sentimentRow').onclick = () => { window.location.href = 'sentiment.html'; };
  const embedAddBtn = $('embedAddBtn');
  if (embedAddBtn) embedAddBtn.onclick = () => {
    const entry = currentFiltered[currentIndex];
    if (entry) postToHost({ type: 'add-card', entryId: entry.id });
  };
  $('exportItem').onclick = async () => { await exportFavorites(); closeSheet(); };
  $('importItem').onclick = async () => { await importFavorites(); closeSheet(); };
  $('clearPositionItem').onclick = () => {
    localStorage.removeItem('shuqingbu-position');
    showToast('已清除阅读位置');
    closeSheet();
  };

  /* 搜索：输入即筛选，自动切到列表；清空后回到卡片 */
  const input = $('searchInput');
  input.addEventListener('input', () => {
    searchQuery = input.value;
    if (searchQuery.trim() && !isListView) {
      isListView = true;
      autoListed = true;
    } else if (!searchQuery.trim() && autoListed) {
      isListView = false;
      autoListed = false;
    }
    applyFilters();
  });

  input.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    const v = input.value.trim();
    if (v.charAt(0) !== '#') return;
    const id = parseInt(v.slice(1), 10);
    if (isNaN(id)) return;
    if (jumpTo(id)) {
      input.value = '';
      searchQuery = '';
      autoListed = false;
      renderCond();
    } else {
      showToast('未找到 #' + id);
    }
  });

  /* 列表点击 */
  $('listView').addEventListener('click', (e) => {
    const fav = e.target.closest('[data-fav]');
    if (fav) {
      e.stopPropagation();
      const id = Number(fav.dataset.fav);
      if (!db) { showToast('收藏功能不可用'); return; }
      toggleFavorite(id).then(() => {
        render();
        showToast(favorites.has(id) ? '已收集' : '已取消收集');
      });
      return;
    }
    const item = e.target.closest('.list-item');
    if (!item) return;
    currentIndex = Number(item.dataset.idx);
    isListView = false;
    autoListed = false;
    render();
    saveReadingPosition();
  });

  /* 手机端左右滑动：左滑下一条，右滑上一条 */
  const card = $('cardView');
  let sx = null, sy = null, axis = null;

  card.addEventListener('touchstart', (e) => {
    if (e.touches.length !== 1 || isListView) return;
    sx = e.touches[0].clientX;
    sy = e.touches[0].clientY;
    axis = null;
  }, { passive: true });

  card.addEventListener('touchmove', (e) => {
    if (sx === null || axis) return;
    const dx = e.touches[0].clientX - sx;
    const dy = e.touches[0].clientY - sy;
    if (Math.abs(dx) > 14 && Math.abs(dx) > Math.abs(dy) * 1.4) axis = 'x';
    else if (Math.abs(dy) > 14) axis = 'y';
  }, { passive: true });

  function endTouch(e, cancelled) {
    if (sx === null) return;
    const t = e.changedTouches[0];
    const dx = t.clientX - sx;
    const dy = t.clientY - sy;
    const horizontal = axis === 'x';
    sx = null; sy = null; axis = null;
    if (cancelled || !horizontal) return;
    if (Math.abs(dx) < 46 || Math.abs(dx) < Math.abs(dy) * 1.2) return;
    step(dx < 0 ? 1 : -1);
  }

  card.addEventListener('touchend', (e) => endTouch(e, false), { passive: true });
  card.addEventListener('touchcancel', (e) => endTouch(e, true), { passive: true });

  document.addEventListener('keydown', (e) => {
    const tag = e.target && e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target && e.target.isContentEditable)) return;
    if (e.key === 'ArrowLeft') step(-1);
    if (e.key === 'ArrowRight') step(1);
    if (e.key === ' ') {
      /* 焦点在按钮/链接上时，空格交给它自己（激活按钮），不抢去随机 */
      if (e.target && e.target.closest && e.target.closest('button, a, [role="button"]')) return;
      e.preventDefault();
      randomEntry();
    }
    if (e.key === 'f' || e.key === 'F') $('favBtn').click();
    if (e.key === '/') { e.preventDefault(); input.focus(); }
    if (e.key === 'Escape') closeSheet();
  });
}

/* ================= 启动 ================= */
async function init() {
  try {
    const resp = await fetch('data/entries.json');
    entries = await resp.json();

    try {
      db = await openDB();
      await loadFavorites();
    } catch (err) {
      console.warn('IndexedDB 不可用，收藏功能受限:', err);
      db = null;
    }

    initKeepPosition();
    initAnim();
    initFont();
    buildCatGrid();

    /* 从分类页返回（嵌入在卡片整理页时，不抢主阅读页的这组跳转上下文） */
    let fromCategories = false;
    const selectedCat = IS_EMBED ? null : localStorage.getItem('selected-category');
    if (selectedCat !== null) {
      localStorage.removeItem('selected-category');
      fromCategories = true;
      if (selectedCat && entries.some(e => e.categories.includes(selectedCat))) {
        currentCategory = selectedCat;
      }
    }

    applyFilters();

    /* ?entry= 是从卡片整理页的阅读窗带过来的当前条目，优先级最高；
       其次是情感词典的 focus-entry；再次才是上次的阅读位置 */
    const queryEntry = parseInt(new URLSearchParams(location.search).get('entry') || '', 10);
    const jumpedByQuery = isFinite(queryEntry) && entries.some(e => e.id === queryEntry) && jumpTo(queryEntry);
    const focusId = IS_EMBED ? NaN : parseInt(localStorage.getItem('focus-entry') || '', 10);
    const position = keepReadingPosition ? loadReadingPosition() : null;
    if (jumpedByQuery) {
      /* 已定位到 ?entry= 指定的条目 */
    } else if (focusId && jumpTo(focusId)) {
      localStorage.removeItem('focus-entry');
    } else if (position && position.entryId) {
      if (!fromCategories && position.category) {
        currentCategory = entries.some(e => e.categories.includes(position.category)) ? position.category : '';
      }
      favFilter = !!position.favFilter;
      excerptFilter = !!position.excerptFilter;
      isListView = position.view === 'list';
      applyFilters();
      const idx = currentFiltered.findIndex(e => e.id === position.entryId);
      if (idx >= 0) {
        currentIndex = idx;
      } else {
        randomEntry();
      }
      render();
      renderCond();
    } else if (fromCategories) {
      currentIndex = 0;
      render();
    } else {
      randomEntry();
    }

    initTheme();
    bindEvents();
    syncSheet();
    if (IS_EMBED) {
      window.addEventListener('message', onHostMessage);
      bindHostPan();
    }
    updateEmbedAddBtn();

    /* 兜底：万一没渲染出来 */
    if (currentFiltered.length && !$('entryContent').textContent.trim() && !isListView) {
      randomEntry();
    }

    if (IS_EMBED) postToHost({ type: 'ready' });

    if (window.location.search.includes('_=') || (!IS_EMBED && jumpedByQuery)) {
      const clean = new URL(window.location.href);
      clean.searchParams.delete('_');
      /* 独立阅读页的 ?entry= 是深链：用一次就收掉，之后刷新交给「保持阅读位置」 */
      if (!IS_EMBED && jumpedByQuery) clean.searchParams.delete('entry');
      window.history.replaceState({}, '', clean.pathname + clean.search + clean.hash);
    }
  } catch (error) {
    console.error('初始化失败:', error);
    showToast('加载失败，请刷新重试');
  }
}

init();

/* 另一个窗口（卡片整理页）改了主题 / 字体时，阅读窗跟着变 */
window.addEventListener('storage', (e) => {
  if (e.key === 'theme' || e.key === null) {
    const isLight = localStorage.getItem('theme') === 'light';
    document.documentElement.classList.toggle('light', isLight);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = isLight ? '#ffffff' : '#0d0d0d';
    updateThemeUI();
  }
  if (e.key === 'shuqingbu-font' || e.key === null) {
    const saved = localStorage.getItem('shuqingbu-font');
    currentFont = ['sans', 'serif', 'kai', 'system'].includes(saved) ? saved : 'sans';
    applyFontClass();
    updateFontUI();
  }
});

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('sw.js', { scope: '.' });
}
