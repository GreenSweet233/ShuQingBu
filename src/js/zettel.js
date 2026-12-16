/* ==========================================================================
   卡片整理（Zettelkasten）

   规则：
   - 卡片只来自现有条目，正文只读；同一张条目在画布上只开一张。
   - 卡片可多开、拖动（卡片头）、拉伸（右下角）、关闭（×）。
   - 连线：从四边中点的小圆点拖到另一张卡。默认无向，工具栏可切单向；
     选中已有连线后可循环「无向 → A→B → B→A」或删除。
   - 单块画布，改动写 localStorage；导入/导出为单个 JSON 文件。
   ========================================================================== */
(function () {
  'use strict';

  const ZKEY = 'shuqingbu-zettel-v1';
  const HINT_KEY = 'shuqingbu-zettel-hint';
  const WORLD = 8000;
  const MIN_W = 170;
  const MIN_H = 120;
  const DEFAULT_W = 320;
  const DEFAULT_H = 200;
  const MIN_K = 0.1;
  const MAX_K = 2.5;
  const NS = 'http://www.w3.org/2000/svg';
  const PICK_PAGE = 60;
  const NOTE_MAX = 4000;
  const NOTE_MAX_H = 220;
  const HISTORY_MAX = 30;

  const canvas = document.getElementById('canvas');
  const world = document.getElementById('world');
  const linkLayer = document.getElementById('linkLayer');
  const emptyBox = document.getElementById('ztEmpty');
  const statEl = document.getElementById('ztStat');
  const toastEl = document.getElementById('toast');
  const mask = document.getElementById('mask');
  const picker = document.getElementById('picker');
  const pickerSearch = document.getElementById('pickerSearch');
  const pickerList = document.getElementById('pickerList');
  const pickerStat = document.getElementById('pickerStat');
  const fileInput = document.getElementById('fileInput');
  const linkBar = document.getElementById('linkBar');
  const linkDirBtn = document.getElementById('linkDirBtn');
  const dirBtn = document.getElementById('dirBtn');
  const undoBtn = document.getElementById('undoBtn');
  const pkCat = document.getElementById('pkCat');
  const pkYear = document.getElementById('pkYear');
  const pkExcerpt = document.getElementById('pkExcerpt');
  const pkUnused = document.getElementById('pkUnused');
  const settingsSheet = document.getElementById('settings');

  let entries = [];
  let entryMap = new Map();
  let state = { view: { x: 0, y: 0, k: 1 }, cards: [], links: [] };

  const cardViews = new Map();
  const linkViews = new Map();
  const pointers = new Map();

  let selectedCard = null;
  let selectedLink = null;
  let dirMode = false;
  let zTop = 0;
  let uidSeq = 0;
  let saveTimer = 0;
  let linkRaf = 0;
  let pickerQuery = '';
  let panBase = null;
  let pinchBase = null;

  const history = [];
  let pickerCat = '';
  let pickerYear = '';
  let pickerExcerpt = false;
  let pickerUnused = false;
  let pickerShown = PICK_PAGE;
  let currentFont = 'sans';

  /* ================= 小工具 ================= */
  function $(id) { return document.getElementById(id); }
  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  function esc(s) {
    return String(s).replace(/[&<>"']/g, c => ESC_MAP[c]);
  }
  function clamp(v, a, b) {
    return v < a ? a : (v > b ? b : v);
  }
  function num(v, d) {
    const n = Number(v);
    return isFinite(n) ? n : d;
  }
  function uid(prefix) {
    let id;
    do {
      uidSeq += 1;
      id = prefix + Date.now().toString(36) + uidSeq.toString(36);
    } while (state.cards.some(c => c.id === id) || state.links.some(l => l.id === id));
    return id;
  }
  function cardById(id) {
    for (let i = 0; i < state.cards.length; i++) {
      if (state.cards[i].id === id) return state.cards[i];
    }
    return null;
  }
  function cardElOf(card) {
    const v = cardViews.get(card.id);
    return v ? v.el : null;
  }
  function cardCenter(card) {
    return { x: card.x + card.w / 2, y: card.y + card.h / 2 };
  }
  function rectEdge(card, tx, ty) {
    const cx = card.x + card.w / 2;
    const cy = card.y + card.h / 2;
    let dx = tx - cx;
    let dy = ty - cy;
    if (Math.abs(dx) < 0.001 && Math.abs(dy) < 0.001) { dx = 1; dy = 0; }
    const sx = dx ? (card.w / 2) / Math.abs(dx) : Infinity;
    const sy = dy ? (card.h / 2) / Math.abs(dy) : Infinity;
    const s = Math.min(sx, sy);
    return { x: cx + dx * s, y: cy + dy * s };
  }

  /* 默认宽度：桌面 320，窄屏按画布宽度收一点，但不少于 240 */
  function defaultCardWidth() {
    const avail = canvas.clientWidth - 32;
    return Math.round(clamp(Math.min(DEFAULT_W, avail), 240, DEFAULT_W));
  }

  /* 让卡片按当前宽度长到能放下全部文字。
     先把正文临时改成按内容撑高（取消 flex:1 的拉伸），量出自然高度，
     再加头部、元信息和上下边框；整个过程同步完成，不会闪出超长卡。 */
  function fitCardHeight(card, el) {
    if (!card || !el) return;
    const head = el.querySelector('.zc-head');
    const body = el.querySelector('.zc-body');
    const meta = el.querySelector('.zc-meta');
    const noteWrap = el.querySelector('.zc-note');
    if (!head || !body) return;

    const prevStyle = body.style.cssText;
    body.style.flex = '0 0 auto';
    body.style.height = 'auto';
    /* 固定预留纵向滚动条宽度，避免“量的时候没滚动条、放进去后出现滚动条”导到少算一行 */
    body.style.overflowY = 'scroll';
    const bodyH = body.offsetHeight;
    body.style.cssText = prevStyle;

    const metaH = meta ? meta.offsetHeight : 0;
    const noteH = noteWrap && noteWrap.offsetHeight ? noteWrap.offsetHeight : 0;
    let need = Math.ceil(head.offsetHeight + bodyH + metaH + noteH + 2) + 1;
    card.h = clamp(need, MIN_H, WORLD - card.y);
    el.style.height = card.h + 'px';

    /* 兜底：字体/滚动条造成的 1~2 行误差，再补一次 */
    const diff = body.scrollHeight - body.clientHeight;
    if (diff > 1) {
      card.h = clamp(card.h + diff, MIN_H, WORLD - card.y);
      el.style.height = card.h + 'px';
    }
  }

  function showToast(msg) {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add('show');
    clearTimeout(toastEl._timer);
    toastEl._timer = setTimeout(() => toastEl.classList.remove('show'), 2200);
  }

  /* ================= 双窗：左卡片整理 / 右阅读 =================
     阅读窗是 index.html?embed=1 的 iframe，两边用 postMessage 联通：
       · 选中画布卡片 → 让阅读窗翻到这张卡的条目
       · 阅读窗翻页 / 随机 / 列表点选 → 画布上对应的卡标成「在读」
       · 阅读窗的「放到画布」→ 把当前条目加到卡片窗
     开关与分隔比例记在 localStorage；卡片窗的浮层都关在左窗里。 */
  const SPLIT_KEY = 'shuqingbu-split-v1';
  const SPLIT_DEFAULT_RATIO = 0.46;
  const WIDE_MQ = '(min-width: 760px), (min-width: 600px) and (orientation: landscape)';
  const wideMq = window.matchMedia ? window.matchMedia(WIDE_MQ) : null;

  const splitEl = document.getElementById('ztSplit');
  const cardsPane = document.getElementById('cardsPane');
  const readerFrame = document.getElementById('readerFrame');
  const readerToggle = document.getElementById('readerToggle');
  const readerToggleLabel = document.getElementById('readerToggleLabel');
  const splitDivider = document.getElementById('splitDivider');

  let splitState = { open: true, ratio: SPLIT_DEFAULT_RATIO };
  let readerReady = false;
  let pendingShowEntry = null;
  let currentReadingId = null;
  let dividerDrag = null;
  let splitResizeRaf = 0;
  let lastCardGestureAt = 0;
  let readerPan = null;

  function isWideSplit() {
    return wideMq ? wideMq.matches : window.innerWidth >= 760;
  }

  function loadSplitState() {
    let raw = null;
    try { raw = JSON.parse(localStorage.getItem(SPLIT_KEY) || 'null'); } catch (err) { raw = null; }
    if (raw && typeof raw === 'object') {
      if (typeof raw.open === 'boolean') splitState.open = raw.open;
      if (isFinite(Number(raw.ratio))) splitState.ratio = Number(raw.ratio);
    }
    splitState.ratio = clamp(splitState.ratio, 0.2, 0.8);
  }

  function saveSplitState() {
    try { localStorage.setItem(SPLIT_KEY, JSON.stringify(splitState)); } catch (err) { /* 忽略 */ }
  }

  /* 当前视口与方向下允许的阅读窗占比。分隔条固定 24px，与 CSS 保持一致。 */
  function splitLimits() {
    const r = splitEl.getBoundingClientRect();
    const wide = isWideSplit();
    const total = wide ? r.width : r.height;
    const divider = 24;
    /* 比例是相对整条主轴（含分隔条）的：阅读窗 flex-basis 的百分比就是这样解析的 */
    /* 非宽屏要给两个窗各自的页头 / 底栏留出 chrome（阅读 126px、卡片 119px），
       不然拖到极限会只剩一个编号或一条工具条。 */
    const minReader = wide ? 300 : 280;
    const minCards = wide ? 340 : 320;
    let lo = Math.max(0.2, Math.min(minReader / total, 0.65));
    let hi = Math.min(0.8, Math.max(1 - (minCards + divider) / total, 0.35));
    if (hi < lo) { const mid = (lo + hi) / 2; lo = mid - 0.02; hi = mid + 0.02; }
    return { lo: lo, hi: hi, wide: wide, total: total };
  }

  function currentRatio() {
    const lim = splitLimits();
    return clamp(splitState.ratio, lim.lo, lim.hi);
  }

  function refreshCompact() {
    if (!cardsPane) return;
    cardsPane.classList.toggle('zt-compact', cardsPane.clientWidth < 520 || window.innerWidth <= 480);
  }

  function renderSplitUI() {
    if (!splitEl) return;
    const wide = isWideSplit();
    const ratio = currentRatio();
    const lim = splitLimits();
    splitEl.style.setProperty('--zt-reader-ratio', (ratio * 100).toFixed(2) + '%');
    document.body.classList.toggle('reader-collapsed', !splitState.open);
    document.documentElement.dataset.reader = splitState.open ? 'open' : 'closed';
    readerToggle.setAttribute('aria-expanded', splitState.open ? 'true' : 'false');
    readerToggleLabel.textContent = splitState.open ? '收起阅读' : '展开阅读';
    readerToggle.title = splitState.open ? '收起阅读面板，只留卡片' : '展开阅读面板，一边读一边整理';
    splitDivider.setAttribute('aria-orientation', wide ? 'vertical' : 'horizontal');
    splitDivider.setAttribute('aria-label', wide ? '拖动调整阅读面板宽度，双击复位' : '拖动调整阅读面板高度，双击复位');
    splitDivider.setAttribute('aria-valuemin', String(Math.round(lim.lo * 100)));
    splitDivider.setAttribute('aria-valuemax', String(Math.round(lim.hi * 100)));
    splitDivider.setAttribute('aria-valuenow', String(Math.round(ratio * 100)));
    const emptyNote = document.getElementById('ztEmptyNote');
    if (emptyNote) {
      emptyNote.textContent = splitState.open
        ? ((wide ? '在右边' : '在下方') + '读到喜欢的句子，点「放到画布」就会出现在这里；也可以点下方「添加卡片」挑几张，拖一拖，再连起来')
        : '点右上角「展开阅读」可以一边读一边整理；也可以点下方「添加卡片」挑几张，拖一拖，再连起来';
    }
    refreshCompact();
  }

  function postToReader(msg) {
    if (!readerFrame || !readerFrame.contentWindow) return;
    const origin = location.origin === 'null' ? '*' : location.origin;
    try {
      readerFrame.contentWindow.postMessage(Object.assign({ source: 'shuqingbu-zettel' }, msg), origin);
    } catch (err) { /* 忽略 */ }
  }

  function sendCanvasState() {
    if (!readerReady) return;
    postToReader({ type: 'canvas', entryIds: state.cards.map(c => c.entryId) });
  }

  function flushPendingShow() {
    if (!readerReady || !splitState.open || pendingShowEntry === null) return;
    const id = pendingShowEntry;
    /* 等阅读窗回一条 entry 再清 pending，避免它初始化时的旧条目把高亮带回去 */
    postToReader({ type: 'show-entry', entryId: id });
  }

  function showEntryInReader(entryId) {
    if (entryId === null || entryId === undefined) return;
    currentReadingId = entryId;
    pendingShowEntry = entryId;
    refreshReadingHighlight();
    flushPendingShow();
  }

  function refreshReadingHighlight() {
    const target = splitState.open ? currentReadingId : null;
    cardViews.forEach((v, cid) => {
      const card = cardById(cid);
      v.el.classList.toggle('reading', !!target && !!card && card.entryId === target);
    });
  }

  function handleReaderAddCard(entryId) {
    const entry = entryMap.get(entryId);
    if (!entry) return;
    const existing = state.cards.find(c => c.entryId === entryId);
    if (existing) {
      focusCard(existing);
      showToast('这张卡已经在画布上了');
      return;
    }
    const card = addCardForEntry(entry);
    if (card) {
      focusCard(card);
      showToast('已放到画布');
    }
  }

  function syncEntryUrl(entryId) {
    try {
      const url = new URL(location.href);
      if (entryId === null || entryId === undefined || !isFinite(Number(entryId))) url.searchParams.delete('entry');
      else url.searchParams.set('entry', String(entryId));
      url.searchParams.delete('reader');
      window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash);
    } catch (err) { /* 忽略 */ }
  }

  /* 阅读窗翻到卡片对应条目时，如果那张卡不在画布可视区里，平移过去（不改缩放、不抢选中） */
  function bringCardIntoView(card) {
    if (!card || pointers.size > 0 || dividerDrag || document.body.classList.contains('zt-resizing')) return;
    const r = canvas.getBoundingClientRect();
    const v = state.view;
    const sx = card.x * v.k + v.x;
    const sy = card.y * v.k + v.y;
    const ex = (card.x + card.w) * v.k + v.x;
    const ey = (card.y + card.h) * v.k + v.y;
    const visible = ex > 40 && sx < r.width - 40 && ey > 40 && sy < r.height - 40;
    if (visible) return;
    v.x = r.width / 2 - (card.x + card.w / 2) * v.k;
    v.y = r.height / 2 - (card.y + card.h / 2) * v.k;
    applyView();
    scheduleSave();
  }

  function applyReadingEntry(id) {
    currentReadingId = id;
    refreshReadingHighlight();
    syncEntryUrl(id);
    if (splitState.open && id !== null) {
      const card = state.cards.find(c => c.entryId === id);
      if (card) bringCardIntoView(card);
    }
  }


  /* ---------- 在阅读窗里按住中键拖动：同样平移左侧卡片画布的镜头 ----------
     阅读窗是 iframe，指针事件不会冒泡到本页；那边把屏幕坐标发过来，
     这里按位移量改 state.view。拖动跨出阅读窗时，本页的 pointermove 兜底继续。 */
  function moveReaderPan(screenX, screenY) {
    if (!readerPan || !isFinite(screenX) || !isFinite(screenY)) return;
    state.view.x = readerPan.vx + (screenX - readerPan.sx);
    state.view.y = readerPan.vy + (screenY - readerPan.sy);
    applyView();
  }

  function endReaderPan() {
    if (!readerPan) return;
    readerPan = null;
    canvas.classList.remove('panning');
    scheduleSave();
  }

  function onReaderMessage(e) {
    if (!readerFrame || e.source !== readerFrame.contentWindow) return;
    if (e.origin !== location.origin && e.origin !== 'null') return;
    const d = e.data;
    if (!d || typeof d !== 'object' || d.source !== 'shuqingbu-reader') return;

    if (d.type === 'ready') {
      readerReady = true;
      sendCanvasState();
      flushPendingShow();
      return;
    }
    if (d.type === 'entry') {
      const id = (typeof d.entryId === 'number' && isFinite(d.entryId)) ? d.entryId : null;
      if (pendingShowEntry !== null) {
        if (pendingShowEntry === id) {
          pendingShowEntry = null;
          applyReadingEntry(id);
        }
        return;
      }
      applyReadingEntry(id);
      return;
    }
    if (d.type === 'entry-missing') {
      if (pendingShowEntry === Number(d.entryId)) pendingShowEntry = null;
      showToast('没找到对应的条目');
      return;
    }
    if (d.type === 'add-card') {
      handleReaderAddCard(Number(d.entryId));
    }
    if (d.type === 'pan-start') {
      readerPan = {
        sx: Number(d.screenX) || 0,
        sy: Number(d.screenY) || 0,
        vx: state.view.x,
        vy: state.view.y
      };
      canvas.classList.add('panning');
      return;
    }
    if (d.type === 'pan-move') {
      moveReaderPan(Number(d.screenX), Number(d.screenY));
      return;
    }
    if (d.type === 'pan-end') {
      endReaderPan();
    }
  }

  /* ---------- 分隔条：拖拽改比例、双击复位、方向键微调 ---------- */
  function onDividerDown(e) {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    e.preventDefault();
    const wide = isWideSplit();
    dividerDrag = { pointerId: e.pointerId, wide: wide };
    document.body.classList.add('zt-resizing', wide ? 'zt-resizing-x' : 'zt-resizing-y');
    try { splitDivider.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }
  }

  function onDividerMove(e) {
    if (!dividerDrag || e.pointerId !== dividerDrag.pointerId) return;
    const r = splitEl.getBoundingClientRect();
    let ratio;
    if (dividerDrag.wide) {
      ratio = 1 - (e.clientX - r.left + 12) / Math.max(r.width, 1);
    } else {
      ratio = 1 - (e.clientY - r.top + 12) / Math.max(r.height, 1);
    }
    splitState.ratio = ratio;
    renderSplitUI();
  }

  function onDividerUp(e) {
    if (!dividerDrag || (e.pointerId !== undefined && e.pointerId !== dividerDrag.pointerId)) return;
    const d = dividerDrag;
    dividerDrag = null;
    document.body.classList.remove('zt-resizing', 'zt-resizing-x', 'zt-resizing-y');
    try { splitDivider.releasePointerCapture(d.pointerId); } catch (err) { /* 忽略 */ }
    splitState.ratio = currentRatio();
    renderSplitUI();
    saveSplitState();
  }

  function onDividerKey(e) {
    const wide = isWideSplit();
    let delta = 0;
    if (wide) {
      if (e.key === 'ArrowLeft') delta = 0.02;
      else if (e.key === 'ArrowRight') delta = -0.02;
    } else {
      if (e.key === 'ArrowUp') delta = 0.02;
      else if (e.key === 'ArrowDown') delta = -0.02;
    }
    if (!delta) return;
    e.preventDefault();
    const lim = splitLimits();
    splitState.ratio = clamp(currentRatio() + delta, lim.lo, lim.hi);
    renderSplitUI();
    saveSplitState();
  }

  function onViewportResize() {
    if (dividerDrag) return;
    if (splitResizeRaf) return;
    splitResizeRaf = requestAnimationFrame(() => {
      splitResizeRaf = 0;
      renderSplitUI();
    });
  }

  /* ---------- 主题 / 字体跨窗同步（另一个文档改 localStorage 时触发 storage） ---------- */
  function syncThemeFromStorage() {
    const isLight = localStorage.getItem('theme') === 'light';
    document.documentElement.classList.toggle('light', isLight);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = isLight ? '#ffffff' : '#0d0d0d';
    updateThemeUI();
  }

  function syncFontFromStorage() {
    const saved = localStorage.getItem('shuqingbu-font');
    currentFont = saved in FONT_LABEL ? saved : 'sans';
    applyFontClass();
    updateFontUI();
    refitAutoCards();
  }

  function onStorage(e) {
    if (e.key === 'theme' || e.key === null) syncThemeFromStorage();
    if (e.key === 'shuqingbu-font' || e.key === null) syncFontFromStorage();
  }

  function initSplit() {
    loadSplitState();
    const params = new URLSearchParams(window.location.search);
    const entryParam = parseInt(params.get('entry') || '', 10);
    const validEntry = (isFinite(entryParam) && entryMap.has(entryParam)) ? entryParam : null;
    /* 从阅读页点「卡片整理」进来时带 ?entry=…&reader=1：展开阅读并显示正在读的那条。
       普通刷新只带 ?entry=（同步自当前阅读条），仍尊重上次收起 / 展开的选择。 */
    if (validEntry !== null && params.get('reader') === '1') {
      splitState.open = true;
      saveSplitState();
    }
    bindSplitUI();
    renderSplitUI();
    readerFrame.src = 'index.html?embed=1' + (validEntry !== null ? '&entry=' + validEntry : '');
    syncEntryUrl(validEntry);
  }

  function bindSplitUI() {
    window.addEventListener('message', onReaderMessage);

    readerToggle.addEventListener('click', () => {
      splitState.open = !splitState.open;
      saveSplitState();
      renderSplitUI();
      refreshReadingHighlight();
      if (splitState.open) {
        if (pendingShowEntry !== null) {
          flushPendingShow();
        } else if (currentReadingId !== null) {
          const card = state.cards.find(c => c.entryId === currentReadingId);
          if (card) bringCardIntoView(card);
        }
      }
    });

    splitDivider.addEventListener('pointerdown', onDividerDown);
    splitDivider.addEventListener('pointermove', onDividerMove);
    splitDivider.addEventListener('pointerup', onDividerUp);
    splitDivider.addEventListener('pointercancel', onDividerUp);
    splitDivider.addEventListener('lostpointercapture', onDividerUp);
    splitDivider.addEventListener('dblclick', () => {
      splitState.ratio = SPLIT_DEFAULT_RATIO;
      renderSplitUI();
      saveSplitState();
    });
    splitDivider.addEventListener('keydown', onDividerKey);

    window.addEventListener('resize', onViewportResize);
    if (window.visualViewport) window.visualViewport.addEventListener('resize', onViewportResize);
    if (wideMq) {
      if (wideMq.addEventListener) wideMq.addEventListener('change', onViewportResize);
      else if (wideMq.addListener) wideMq.addListener(onViewportResize);
    }
    window.addEventListener('storage', onStorage);
    window.addEventListener('blur', () => {
      if (dividerDrag) onDividerUp({ pointerId: dividerDrag.pointerId });
      if (readerPan) endReaderPan();
    });

    /* 阅读窗里的中键拖动跨出 iframe 后，指针事件可能落回本页：用屏幕坐标接着平移 */
    window.addEventListener('pointermove', e => {
      if (!readerPan || e.pointerType !== 'mouse') return;
      if ((e.buttons & 4) === 0) return;
      moveReaderPan(e.screenX, e.screenY);
    });
    window.addEventListener('pointerup', () => { if (readerPan) endReaderPan(); });
    window.addEventListener('pointercancel', () => { if (readerPan) endReaderPan(); });
  }


  /* ================= 撤销 =================
     每次会改变卡片/连线结构的操作前先存一份快照（只存 cards + links），
     撤销时整体换回去并重建。视图不动；如果恢复后一张卡都看不见就自动复位。 */
  function pushHistory(label) {
    history.push({
      cards: JSON.parse(JSON.stringify(state.cards)),
      links: JSON.parse(JSON.stringify(state.links)),
      zTop: zTop,
      label: label
    });
    if (history.length > HISTORY_MAX) history.shift();
    updateUndoBtn();
  }

  function updateUndoBtn() {
    if (!undoBtn) return;
    const n = history.length;
    undoBtn.classList.toggle('off', n === 0);
    undoBtn.setAttribute('aria-disabled', n === 0 ? 'true' : 'false');
    undoBtn.title = n ? '撤销：' + history[n - 1].label + '（Ctrl+Z）' : '没有可撤销的操作';
  }

  function anyCardVisible() {
    const r = canvas.getBoundingClientRect();
    const v = state.view;
    return state.cards.some(c => {
      const sx = c.x * v.k + v.x;
      const sy = c.y * v.k + v.y;
      const ex = (c.x + c.w) * v.k + v.x;
      const ey = (c.y + c.h) * v.k + v.y;
      return ex > 0 && sx < r.width && ey > 0 && sy < r.height;
    });
  }

  function undo() {
    const snap = history.pop();
    if (!snap) {
      updateUndoBtn();
      showToast('没有可撤销的操作');
      return;
    }
    state.cards = snap.cards;
    state.links = snap.links;
    zTop = Math.max(snap.zTop, state.cards.reduce((m, c) => Math.max(m, c.z || 0), 0));
    selectedCard = null;
    selectedLink = null;
    renderAll();
    applyView();
    if (state.cards.length && !anyCardVisible()) fitView();
    if (isPickerOpen()) renderPicker(false);
    updateUndoBtn();
    showToast('已撤销：' + snap.label);
  }

  /* ================= 视图（平移 / 缩放） ================= */
  function applyView() {
    const v = state.view;
    world.style.transform = 'translate3d(' + v.x + 'px,' + v.y + 'px,0) scale(' + v.k + ')';
    scheduleLinks();
  }

  function zoomAt(mx, my, k) {
    const v = state.view;
    const wx = (mx - v.x) / v.k;
    const wy = (my - v.y) / v.k;
    v.k = k;
    v.x = mx - wx * k;
    v.y = my - wy * k;
    applyView();
  }

  function fitView() {
    const r = canvas.getBoundingClientRect();
    if (!state.cards.length) {
      state.view = { x: 0, y: 0, k: 1 };
      applyView();
      scheduleSave();
      return;
    }
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    state.cards.forEach(c => {
      minX = Math.min(minX, c.x);
      minY = Math.min(minY, c.y);
      maxX = Math.max(maxX, c.x + c.w);
      maxY = Math.max(maxY, c.y + c.h);
    });
    const bw = Math.max(maxX - minX, 80);
    const bh = Math.max(maxY - minY, 80);
    const pad = 48;
    const k = clamp(Math.min((r.width - pad * 2) / bw, (r.height - pad * 2) / bh), MIN_K, 1.4);
    state.view.k = k;
    state.view.x = (r.width - bw * k) / 2 - minX * k;
    state.view.y = (r.height - bh * k) / 2 - minY * k;
    applyView();
    scheduleSave();
  }

  /* ================= 持久化 ================= */
  function scheduleSave() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(commit, 260);
  }

  function commit() {
    clearTimeout(saveTimer);
    saveTimer = 0;
    try {
      localStorage.setItem(ZKEY, JSON.stringify({
        app: 'shuqingbu-zettel',
        version: 1,
        view: state.view,
        cards: state.cards,
        links: state.links
      }));
    } catch (err) {
      console.warn('卡片图保存失败:', err);
    }
  }

  function loadGraph() {
    let raw = null;
    try { raw = JSON.parse(localStorage.getItem(ZKEY) || 'null'); }
    catch (err) { raw = null; }
    if (raw && Array.isArray(raw.cards)) return normalizeGraph(raw);
    return { view: { x: 0, y: 0, k: 1 }, cards: [], links: [] };
  }

  function normalizeGraph(raw) {
    const cards = [];
    const ids = new Set();
    (raw.cards || []).forEach((c, i) => {
      if (!c) return;
      let id = typeof c.id === 'string' && c.id ? c.id : 'c' + (i + 1);
      while (ids.has(id)) id = id + '_' + i;
      const w = clamp(Math.round(num(c.w, DEFAULT_W)), MIN_W, WORLD);
      const h = clamp(Math.round(num(c.h, DEFAULT_H)), MIN_H, WORLD);
      const x = clamp(Math.round(num(c.x, 120)), 0, WORLD - w);
      const y = clamp(Math.round(num(c.y, 120)), 0, WORLD - h);
      const entryId = parseInt(c.entryId, 10);
      const note = typeof c.note === 'string' ? c.note.slice(0, NOTE_MAX) : '';
      /* 有批注但没记开关状态时，默认展开，方便打开就能看到 */
      const noteOpen = c.noteOpen === true || (c.noteOpen !== false && note !== '');
      cards.push({
        id: id,
        entryId: isNaN(entryId) ? -1 : entryId,
        x: x, y: y, w: w, h: h,
        z: Math.round(num(c.z, i + 1)),
        auto: c.auto !== false,
        note: note,
        noteOpen: noteOpen
      });
      ids.add(id);
    });

    const links = [];
    const pairs = new Set();
    const dirOf = (v) => Number(v) === -1 ? -1 : (Number(v) === 1 ? 1 : 0);
    (raw.links || []).forEach((l, i) => {
      if (!l) return;
      const a = String(l.a || '');
      const b = String(l.b || '');
      if (a === b || !ids.has(a) || !ids.has(b)) return;
      const key = a < b ? a + '|' + b : b + '|' + a;
      if (pairs.has(key)) return;
      pairs.add(key);
      links.push({
        id: typeof l.id === 'string' && l.id ? l.id : 'l' + (i + 1),
        a: a, b: b,
        dir: dirOf(l.dir)
      });
    });

    let view = { x: 0, y: 0, k: 1 };
    if (raw.view && isFinite(Number(raw.view.k))) {
      view = {
        x: num(raw.view.x, 0),
        y: num(raw.view.y, 0),
        k: clamp(num(raw.view.k, 1), MIN_K, MAX_K)
      };
    }
    return { view: view, cards: cards, links: links };
  }

  /* ================= 卡片渲染 ================= */
  function buildCard(card) {
    const entry = entryMap.get(card.entryId);
    const el = document.createElement('article');
    el.className = 'zc' + (entry ? '' : ' missing');
    el.dataset.id = card.id;
    el.tabIndex = 0;
    el.style.left = card.x + 'px';
    el.style.top = card.y + 'px';
    el.style.width = card.w + 'px';
    el.style.height = card.h + 'px';
    el.style.zIndex = String(card.z || 1);

    const head = document.createElement('div');
    head.className = 'zc-head';
    head.innerHTML =
      '<span class="zc-num">#' + (entry ? esc(entry.id) : esc(card.entryId)) + '</span>' +
      '<button type="button" class="zc-note-btn" aria-label="批注" title="批注">批注</button>' +
      '<button type="button" class="zc-close" aria-label="关闭卡片" title="关闭">×</button>';

    const body = document.createElement('div');
    body.className = 'zc-body';
    if (entry) {
      body.textContent = entry.content;
    } else {
      body.innerHTML = '这条内容已不在条目库里。<br><span class="zc-miss">条目 #' + esc(card.entryId) + '</span>';
    }

    el.appendChild(head);
    el.appendChild(body);

    const metaBits = [];
    if (entry) {
      if (entry.date) metaBits.push(entry.date);
      if (entry.is_excerpt) metaBits.push('摘录');
      (entry.categories || []).slice(0, 2).forEach(cat => metaBits.push(cat));
    } else {
      metaBits.push('缺失条目');
    }
    if (metaBits.length) {
      const meta = document.createElement('div');
      meta.className = 'zc-meta';
      metaBits.forEach(text => {
        const s = document.createElement('span');
        s.textContent = text;
        meta.appendChild(s);
      });
      el.appendChild(meta);
    }

    ['t', 'r', 'b', 'l'].forEach(side => {
      const p = document.createElement('span');
      p.className = 'zc-port p-' + side;
      p.dataset.side = side;
      p.title = '拖到另一张卡片以连线';
      el.appendChild(p);
    });

    /* 批注：自己的话，和条目原文分开存；首次输入前记一次撤销点 */
    const noteWrap = document.createElement('div');
    noteWrap.className = 'zc-note';
    const ta = document.createElement('textarea');
    ta.className = 'zc-note-input';
    ta.placeholder = '写点批注…';
    ta.maxLength = NOTE_MAX;
    ta.rows = 1;
    ta.spellcheck = false;
    ta.value = card.note || '';
    ta.addEventListener('focus', () => { ta._pushed = false; });
    ta.addEventListener('input', () => {
      if (!ta._pushed) {
        pushHistory('写批注');
        ta._pushed = true;
      }
      card.note = ta.value.slice(0, NOTE_MAX);
      syncNote(card, el);
      if (card.auto) {
        fitCardHeight(card, el);
        scheduleLinks();
      }
      scheduleSave();
    });
    noteWrap.appendChild(ta);
    el.appendChild(noteWrap);
    if (card.noteOpen) el.classList.add('note-open');

    const grip = document.createElement('span');
    grip.className = 'zc-grip';
    grip.title = '拖动改变大小（双击恢复自动高度）';
    el.appendChild(grip);

    return { el: el, card: card };
  }

  /* 批注区：同步开关状态、按钮高亮，并让文本框按内容增高（超过上限则内部滚动） */
  function syncNote(card, el) {
    const ta = el.querySelector('.zc-note-input');
    if (!ta) return;
    el.classList.toggle('note-open', !!card.noteOpen);
    const btn = el.querySelector('.zc-note-btn');
    if (btn) btn.classList.toggle('has', !!(card.note && card.note.trim()));
    ta.style.height = 'auto';
    ta.style.height = (card.noteOpen ? Math.min(ta.scrollHeight, NOTE_MAX_H) : 0) + 'px';
  }

  function toggleNote(card, el) {
    card.noteOpen = !card.noteOpen;
    syncNote(card, el);
    if (card.auto) {
      fitCardHeight(card, el);
      scheduleLinks();
    }
    scheduleSave();
    if (card.noteOpen) {
      const ta = el.querySelector('.zc-note-input');
      if (ta) { try { ta.focus(); } catch (err) { /* 忽略 */ } }
    }
  }

  function renderCards() {
    cardViews.forEach(v => v.el.remove());
    cardViews.clear();
    state.cards.forEach(card => {
      const view = buildCard(card);
      world.appendChild(view.el);
      cardViews.set(card.id, view);
      syncNote(card, view.el);
      if (card.auto) fitCardHeight(card, view.el);
      view.el.style.height = card.h + 'px';
    });
    updateStats();
    updateEmpty();
    refreshReadingHighlight();
  }

  function renderAll() {
    selectedCard = null;
    selectedLink = null;
    cardViews.forEach(v => v.el.remove());
    cardViews.clear();
    linkViews.forEach(v => v.g.remove());
    linkViews.clear();
    renderCards();
    refreshLinks();
    updateLinkBar();
    scheduleSave();
    refreshReadingHighlight();
    sendCanvasState();
  }

  function updateStats() {
    if (statEl) statEl.textContent = state.cards.length + ' 张卡片 · ' + state.links.length + ' 条连线';
  }

  function updateEmpty() {
    if (emptyBox) emptyBox.hidden = state.cards.length > 0;
  }

  function raiseCard(card) {
    card.z = ++zTop;
    const el = cardElOf(card);
    if (el) el.style.zIndex = String(card.z);
    scheduleSave();
  }

  function focusCard(card) {
    raiseCard(card);
    const r = canvas.getBoundingClientRect();
    const v = state.view;
    const sx = card.x * v.k + v.x;
    const sy = card.y * v.k + v.y;
    const ex = (card.x + card.w) * v.k + v.x;
    const ey = (card.y + card.h) * v.k + v.y;
    if (ex < 60 || sx > r.width - 60 || ey < 60 || sy > r.height - 60) {
      v.x = r.width / 2 - (card.x + card.w / 2) * v.k;
      v.y = r.height / 2 - (card.y + card.h / 2) * v.k;
      applyView();
      scheduleSave();
    }
    const el = cardElOf(card);
    if (el) {
      el.classList.remove('flash');
      void el.offsetWidth;
      el.classList.add('flash');
      setTimeout(() => el.classList.remove('flash'), 850);
    }
  }

  function findPlace(w, h) {
    const r = canvas.getBoundingClientRect();
    const v = state.view;
    const cx = (r.width / 2 - v.x) / v.k;
    const cy = (r.height / 2 - v.y) / v.k;
    /* 当前可视区在画布世界里的矩形：新卡片必须整张落在里面，
       否则加完就有一半压在底栏外，用户会以为没加成功。 */
    const left = (8 - v.x) / v.k;
    const top = (8 - v.y) / v.k;
    const right = (r.width - 8 - v.x) / v.k;
    const bottom = (r.height - 8 - v.y) / v.k;

    const free = (x, y) => {
      if (x < left || y < top || x + w > right || y + h > bottom) return false;
      if (x < 8 || y < 8 || x + w > WORLD - 8 || y + h > WORLD - 8) return false;
      return !state.cards.some(c =>
        x < c.x + c.w + 14 && x + w + 14 > c.x &&
        y < c.y + c.h + 14 && y + h + 14 > c.y
      );
    };
    for (let i = 0; i < 180; i++) {
      const ang = i * 2.39996323;
      const rad = i === 0 ? 0 : 34 * Math.sqrt(i);
      const x = cx - w / 2 + Math.cos(ang) * rad;
      const y = cy - h / 2 + Math.sin(ang) * rad;
      if (free(x, y)) return { x: Math.round(x), y: Math.round(y) };
    }
    /* 可视区实在放不下整张卡（分屏后画布变矮，高卡片永远塞不进完整可视区）：
       兜底也保证水平方向整张可见、顶部贴住可视区上沿，至少看得到编号和关闭键；
       底部看不全的部分由用户平移画布继续读，而不是把卡片推到屏外。 */
    const step = (state.cards.length % 6) * 26;
    const xLo = clamp(Math.ceil(left), 8, WORLD - w - 8);
    const xHi = clamp(Math.floor(right - w), xLo, WORLD - w - 8);
    const x = clamp(Math.round(cx - w / 2 + step), xLo, xHi);
    let y;
    if (h <= bottom - top) {
      const yLo = clamp(Math.ceil(top), 8, WORLD - h - 8);
      const yHi = clamp(Math.floor(bottom - h), yLo, WORLD - h - 8);
      y = clamp(Math.round(cy - h / 2 + step), yLo, yHi);
    } else {
      y = clamp(Math.ceil(top), 8, WORLD - h - 8);
    }
    return { x: x, y: y };
  }

  function addCardForEntry(entry) {
    if (!entry) return null;
    const existing = state.cards.find(c => c.entryId === entry.id);
    if (existing) {
      focusCard(existing);
      showToast('这张条目已经在画布上了');
      return existing;
    }
    const w = defaultCardWidth();
    pushHistory('添加卡片');
    const card = {
      id: uid('c'),
      entryId: entry.id,
      x: 0,
      y: 0,
      w: w,
      h: MIN_H,
      z: ++zTop,
      auto: true,
      note: '',
      noteOpen: false
    };
    const view = buildCard(card);
    world.appendChild(view.el);
    cardViews.set(card.id, view);
    syncNote(card, view.el);
    fitCardHeight(card, view.el);

    /* 高度量出来之后再找位置，避免按 200px 的预设高度摆放后被撑开压到邻居 */
    const pos = findPlace(card.w, card.h);
    card.x = pos.x;
    card.y = pos.y;
    view.el.style.left = card.x + 'px';
    view.el.style.top = card.y + 'px';

    state.cards.push(card);
    selectCard(card.id);
    showEntryInReader(entry.id);
    refreshLinks();
    updateStats();
    updateEmpty();
    scheduleSave();
    sendCanvasState();
    if (isPickerOpen()) renderPicker(false);
    if (!localStorage.getItem(HINT_KEY)) {
      localStorage.setItem(HINT_KEY, '1');
      showToast('卡片边缘的小圆点拖到另一张卡，就能连线');
    }
    return card;
  }

  function closeCard(id) {
    const card = cardById(id);
    if (!card) return;
    pushHistory('关闭卡片');
    state.cards = state.cards.filter(c => c.id !== id);
    const hadLink = state.links.some(l => l.a === id || l.b === id);
    state.links = state.links.filter(l => l.a !== id && l.b !== id);
    const el = cardElOf(card);
    if (el) el.remove();
    cardViews.delete(id);
    if (selectedCard === id) selectedCard = null;
    if (selectedLink && !state.links.some(l => l.id === selectedLink)) selectedLink = null;
    refreshLinks();
    updateLinkBar();
    updateStats();
    updateEmpty();
    scheduleSave();
    refreshReadingHighlight();
    sendCanvasState();
    if (isPickerOpen()) renderPicker(false);
    if (hadLink) showToast('卡片已关闭，相关连线一并移除');
  }

  /* ================= 连线渲染 ================= */
  function scheduleLinks() {
    if (linkRaf) return;
    linkRaf = requestAnimationFrame(() => {
      linkRaf = 0;
      refreshLinks();
    });
  }

  function createLinkView(link) {
    const g = document.createElementNS(NS, 'g');
    g.setAttribute('class', 'zt-link');
    g.setAttribute('data-id', link.id);

    const hit = document.createElementNS(NS, 'path');
    hit.setAttribute('class', 'zt-link-hit');
    hit.setAttribute('data-id', link.id);

    const line = document.createElementNS(NS, 'path');
    line.setAttribute('class', 'zt-link-line');
    line.setAttribute('fill', 'none');

    const arrow = document.createElementNS(NS, 'polygon');
    arrow.setAttribute('class', 'zt-link-arrow');

    g.appendChild(hit);
    g.appendChild(line);
    g.appendChild(arrow);
    linkLayer.appendChild(g);
    return { g: g, hit: hit, line: line, arrow: arrow };
  }

  function refreshLinks() {
    const k = state.view.k;
    const alive = new Set();

    state.links.forEach(link => {
      const a = cardById(link.a);
      const b = cardById(link.b);
      if (!a || !b) return;
      alive.add(link.id);

      let lv = linkViews.get(link.id);
      if (!lv) {
        lv = createLinkView(link);
        linkViews.set(link.id, lv);
      }

      const ac = cardCenter(a);
      const bc = cardCenter(b);
      const pa = rectEdge(a, bc.x, bc.y);
      const pb = rectEdge(b, ac.x, ac.y);
      const dir = link.dir | 0;

      let d;
      let arrowPoints = '';
      if (dir) {
        const start = dir > 0 ? pa : pb;
        const tip = dir > 0 ? pb : pa;
        const from = dir > 0 ? ac : bc;
        const to = dir > 0 ? bc : ac;
        let ux = to.x - from.x;
        let uy = to.y - from.y;
        const len = Math.hypot(ux, uy) || 1;
        ux /= len;
        uy /= len;
        const al = 10 / k;
        const bx = tip.x - ux * al;
        const by = tip.y - uy * al;
        const px = -uy;
        const py = ux;
        const aw = al * 0.46;
        arrowPoints = tip.x + ',' + tip.y + ' ' +
          (bx + px * aw) + ',' + (by + py * aw) + ' ' +
          (bx - px * aw) + ',' + (by - py * aw);
        d = 'M' + start.x + ' ' + start.y + 'L' + bx + ' ' + by;
      } else {
        d = 'M' + pa.x + ' ' + pa.y + 'L' + pb.x + ' ' + pb.y;
      }

      const sel = selectedLink === link.id;
      lv.line.setAttribute('d', d);
      lv.line.setAttribute('stroke-width', String((sel ? 2.2 : 1.35) / k));
      lv.hit.setAttribute('d', 'M' + pa.x + ' ' + pa.y + 'L' + pb.x + ' ' + pb.y);
      lv.hit.setAttribute('stroke-width', String(20 / k));
      lv.g.classList.toggle('sel', sel);

      if (arrowPoints) {
        lv.arrow.setAttribute('points', arrowPoints);
        lv.arrow.style.display = '';
      } else {
        lv.arrow.style.display = 'none';
      }
    });

    linkViews.forEach((lv, id) => {
      if (!alive.has(id)) {
        lv.g.remove();
        linkViews.delete(id);
      }
    });
  }

  function addLink(aId, bId, directed) {
    if (aId === bId) return;
    const dup = state.links.find(l =>
      (l.a === aId && l.b === bId) || (l.a === bId && l.b === aId)
    );
    if (dup) {
      selectLink(dup.id);
      showToast('这两张卡片已经连过了');
      return;
    }
    pushHistory('添加连线');
    state.links.push({ id: uid('l'), a: aId, b: bId, dir: directed ? 1 : 0 });
    refreshLinks();
    updateStats();
    scheduleSave();
  }

  function deleteLink(id) {
    if (!state.links.some(l => l.id === id)) return;
    pushHistory('删除连线');
    state.links = state.links.filter(l => l.id !== id);
    if (selectedLink === id) selectedLink = null;
    refreshLinks();
    updateLinkBar();
    updateStats();
    scheduleSave();
  }

  function updateLinkBar() {
    if (!linkBar) return;
    const link = selectedLink ? state.links.find(l => l.id === selectedLink) : null;
    if (!link) {
      selectedLink = null;
      linkBar.hidden = true;
      return;
    }
    const a = cardById(link.a);
    const b = cardById(link.b);
    const la = '#' + (a ? a.entryId : '?');
    const lb = '#' + (b ? b.entryId : '?');
    if (link.dir === 0) {
      linkDirBtn.textContent = '方向：无向';
    } else if (link.dir > 0) {
      linkDirBtn.textContent = '方向：' + la + '→' + lb;
    } else {
      linkDirBtn.textContent = '方向：' + lb + '→' + la;
    }
    linkBar.hidden = false;
  }

  /* ================= 选择 ================= */
  function selectCard(id) {
    selectedCard = id;
    cardViews.forEach((v, cid) => v.el.classList.toggle('sel', cid === id));
    if (selectedLink) {
      selectedLink = null;
      refreshLinks();
      updateLinkBar();
    }
  }

  function selectLink(id) {
    selectedLink = id;
    if (id) {
      selectedCard = null;
      cardViews.forEach(v => v.el.classList.remove('sel'));
    }
    refreshLinks();
    updateLinkBar();
  }

  function clearSelection() {
    selectedCard = null;
    cardViews.forEach(v => v.el.classList.remove('sel'));
    if (selectedLink) {
      selectedLink = null;
      refreshLinks();
      updateLinkBar();
    }
  }

  /* ================= 指针手势 ================= */
  function trackPointer(e, target, onMove, onEnd) {
    const pid = e.pointerId;
    try { target.setPointerCapture(pid); } catch (err) { /* 忽略 */ }

    function move(ev) {
      if (ev.pointerId !== pid) return;
      onMove(ev);
    }
    function end(ev) {
      if (ev.pointerId !== pid) return;
      target.removeEventListener('pointermove', move);
      target.removeEventListener('pointerup', end);
      target.removeEventListener('pointercancel', end);
      try { target.releasePointerCapture(pid); } catch (err) { /* 忽略 */ }
      if (onEnd) onEnd(ev);
    }

    target.addEventListener('pointermove', move);
    target.addEventListener('pointerup', end);
    target.addEventListener('pointercancel', end);
  }

  function startMove(e, card, el) {
    const k = state.view.k;
    const sx = e.clientX;
    const sy = e.clientY;
    const ox = card.x;
    const oy = card.y;
    let moved = false;
    el.classList.add('dragging');

    trackPointer(e, el, ev => {
      const dx = (ev.clientX - sx) / k;
      const dy = (ev.clientY - sy) / k;
      if (Math.abs(dx) > 1 || Math.abs(dy) > 1) moved = true;
      card.x = clamp(ox + dx, 0, WORLD - card.w);
      card.y = clamp(oy + dy, 0, WORLD - card.h);
      el.style.left = card.x + 'px';
      el.style.top = card.y + 'px';
      scheduleLinks();
    }, () => {
      el.classList.remove('dragging');
      if (!moved) return;
      lastCardGestureAt = Date.now();
      card.x = Math.round(card.x);
      card.y = Math.round(card.y);
      el.style.left = card.x + 'px';
      el.style.top = card.y + 'px';
      scheduleLinks();
      scheduleSave();
    });
  }

  function startResize(e, card, el) {
    const k = state.view.k;
    const sx = e.clientX;
    const sy = e.clientY;
    const ow = card.w;
    const oh = card.h;
    let moved = false;

    trackPointer(e, el, ev => {
      const dw = (ev.clientX - sx) / k;
      const dh = (ev.clientY - sy) / k;
      if (Math.abs(dw) > 1 || Math.abs(dh) > 1) moved = true;
      card.w = clamp(Math.round(ow + dw), MIN_W, WORLD - card.x);
      card.h = clamp(Math.round(oh + dh), MIN_H, WORLD - card.y);
      el.style.width = card.w + 'px';
      el.style.height = card.h + 'px';
      scheduleLinks();
    }, () => {
      if (!moved) return;
      lastCardGestureAt = Date.now();
      card.auto = false;
      scheduleLinks();
      scheduleSave();
    });
  }

  function startLinkDrag(e, card, el) {
    const preview = document.createElementNS(NS, 'path');
    preview.setAttribute('class', 'zt-link-preview');
    linkLayer.appendChild(preview);

    const rect = canvas.getBoundingClientRect();
    let target = null;

    function toWorld(ev) {
      return {
        x: (ev.clientX - rect.left - state.view.x) / state.view.k,
        y: (ev.clientY - rect.top - state.view.y) / state.view.k
      };
    }

    function draw(p) {
      const k = state.view.k;
      const anchor = rectEdge(card, p.x, p.y);
      preview.setAttribute('d', 'M' + anchor.x + ' ' + anchor.y + 'L' + p.x + ' ' + p.y);
      preview.setAttribute('stroke-width', String(1.4 / k));
      preview.setAttribute('stroke-dasharray', (6 / k) + ' ' + (4 / k));
    }

    draw(toWorld(e));

    trackPointer(e, el, ev => {
      draw(toWorld(ev));
      const under = document.elementFromPoint(ev.clientX, ev.clientY);
      const hitEl = under && under.closest ? under.closest('.zc') : null;
      const candidate = hitEl ? cardById(hitEl.dataset.id) : null;
      const next = candidate && candidate.id !== card.id ? candidate : null;
      if (target && (!next || next.id !== target.id)) {
        const old = cardElOf(target);
        if (old) old.classList.remove('drop');
      }
      target = next;
      if (target) {
        const tl = cardElOf(target);
        if (tl) tl.classList.add('drop');
      }
    }, () => {
      preview.remove();
      lastCardGestureAt = Date.now();
      if (target) {
        const tl = cardElOf(target);
        if (tl) tl.classList.remove('drop');
        addLink(card.id, target.id, dirMode);
      }
    });
  }

  /* 卡片上的按下事件：整个卡片交给世界容器代理 */
  world.addEventListener('pointerdown', e => {
    const cardEl = e.target.closest ? e.target.closest('.zc') : null;
    if (!cardEl) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    const card = cardById(cardEl.dataset.id);
    if (!card) return;

    raiseCard(card);
    selectCard(card.id);

    if (e.target.closest('.zc-note-btn')) {
      e.preventDefault();
      e.stopPropagation();
      toggleNote(card, cardEl);
      const noteEntry = entryMap.get(card.entryId);
      if (noteEntry) showEntryInReader(noteEntry.id);
      return;
    }
    if (e.target.closest('.zc-note')) {
      /* 批注框里只让光标和选字工作，不触发拖动/拉伸/连线 */
      return;
    }
    if (e.target.closest('.zc-close')) {
      e.preventDefault();
      e.stopPropagation();
      closeCard(card.id);
      return;
    }
    if (e.target.closest('.zc-grip')) {
      e.preventDefault();
      e.stopPropagation();
      startResize(e, card, cardEl);
      return;
    }
    if (e.target.closest('.zc-port')) {
      e.preventDefault();
      e.stopPropagation();
      startLinkDrag(e, card, cardEl);
      return;
    }
    if (e.target.closest('.zc-head')) {
      e.preventDefault();
      startMove(e, card, cardEl);
    }
  });

  /* 轻点卡片（不是拖、拉、连线）才把阅读窗翻到这张卡的条目；
     拖动整理卡片不会打断正在读的那一条。 */
  world.addEventListener('click', e => {
    if (Date.now() - lastCardGestureAt < 400) return;
    const cardEl = e.target.closest ? e.target.closest('.zc') : null;
    if (!cardEl) return;
    if (e.target.closest('.zc-close') || e.target.closest('.zc-grip') || e.target.closest('.zc-port')) return;
    const card = cardById(cardEl.dataset.id);
    if (!card) return;
    const entry = entryMap.get(card.entryId);
    if (entry) showEntryInReader(entry.id);
  });

  /* 卡片正文撑满后，字体会异步加载，字体就绪后再校正一次自动高度 */
  function refitAutoCards() {
    let changed = false;
    cardViews.forEach(v => {
      if (!v.card.auto) return;
      const before = v.card.h;
      fitCardHeight(v.card, v.el);
      if (v.card.h !== before) changed = true;
    });
    if (changed) {
      refreshLinks();
      scheduleSave();
    }
  }

  /* 连线命中：点击选中（中键留给画布平移） */
  linkLayer.addEventListener('pointerdown', e => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    const hit = e.target.closest ? e.target.closest('.zt-link-hit') : null;
    if (!hit) return;
    e.preventDefault();
    e.stopPropagation();
    selectLink(hit.dataset.id);
  });

  /* 画布空白：单指平移、双指缩放；轻点取消选中 */
  function pinchStart() {
    const pts = Array.from(pointers.values()).slice(0, 2);
    if (pts.length < 2) { pinchBase = null; return; }
    const dx = pts[0].x - pts[1].x;
    const dy = pts[0].y - pts[1].y;
    pinchBase = {
      d: Math.hypot(dx, dy) || 1,
      mx: (pts[0].x + pts[1].x) / 2,
      my: (pts[0].y + pts[1].y) / 2,
      vx: state.view.x,
      vy: state.view.y,
      k: state.view.k
    };
  }

  canvas.addEventListener('pointerdown', e => {
    const isMiddle = e.pointerType === 'mouse' && e.button === 1;
    if (e.pointerType === 'mouse' && e.button !== 0 && !isMiddle) return;

    if (isMiddle) {
      /* 中键拖动：不管落在空白、卡片还是连线上，都平移视图 */
      e.preventDefault();
      canvas.classList.add('panning');
    } else {
      if (e.target.closest && e.target.closest('.zc')) return;

      const hit = e.target.closest ? e.target.closest('.zt-link-hit') : null;
      if (hit) return; /* 交给 linkLayer 的选择逻辑，不进入平移 */
    }

    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }

    if (pointers.size === 1) {
      panBase = {
        x: e.clientX,
        y: e.clientY,
        vx: state.view.x,
        vy: state.view.y,
        moved: false,
        middle: isMiddle
      };
      pinchBase = null;
    } else if (pointers.size >= 2) {
      panBase = null;
      pinchStart();
    }
  });

  canvas.addEventListener('pointermove', e => {
    if (!pointers.has(e.pointerId)) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

    if (pinchBase && pointers.size >= 2) {
      const pts = Array.from(pointers.values()).slice(0, 2);
      const dx = pts[0].x - pts[1].x;
      const dy = pts[0].y - pts[1].y;
      const d = Math.hypot(dx, dy) || pinchBase.d;
      const mx = (pts[0].x + pts[1].x) / 2;
      const my = (pts[0].y + pts[1].y) / 2;
      const k = clamp(pinchBase.k * (d / pinchBase.d), MIN_K, MAX_K);
      const wx = (pinchBase.mx - pinchBase.vx) / pinchBase.k;
      const wy = (pinchBase.my - pinchBase.vy) / pinchBase.k;
      state.view.k = k;
      state.view.x = mx - wx * k;
      state.view.y = my - wy * k;
      applyView();
      return;
    }

    if (panBase) {
      const dx = e.clientX - panBase.x;
      const dy = e.clientY - panBase.y;
      if (!panBase.moved && Math.abs(dx) + Math.abs(dy) > 3) {
        panBase.moved = true;
        canvas.classList.add('panning');
      }
      state.view.x = panBase.vx + dx;
      state.view.y = panBase.vy + dy;
      applyView();
    }
  });

  function endCanvasPointer(e) {
    if (!pointers.has(e.pointerId)) return;
    pointers.delete(e.pointerId);
    try { canvas.releasePointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }

    if (pointers.size === 0) {
      const tapped = panBase && !panBase.moved && !panBase.middle;
      panBase = null;
      pinchBase = null;
      canvas.classList.remove('panning');
      if (tapped) clearSelection();
      scheduleSave();
    } else if (pointers.size === 1) {
      const p = Array.from(pointers.values())[0];
      panBase = { x: p.x, y: p.y, vx: state.view.x, vy: state.view.y, moved: true, middle: false };
      pinchBase = null;
    } else {
      pinchStart();
    }
  }

  canvas.addEventListener('pointerup', endCanvasPointer);
  canvas.addEventListener('pointercancel', endCanvasPointer);

  canvas.addEventListener('wheel', e => {
    if (e.target.closest && e.target.closest('.zc')) return; /* 卡片正文自己滚动 */
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const k = clamp(state.view.k * Math.exp(-e.deltaY * 0.0016), MIN_K, MAX_K);
    zoomAt(e.clientX - rect.left, e.clientY - rect.top, k);
    scheduleSave();
  }, { passive: false });

  /* 中键：屏蔽浏览器自带的中键滚动/自动滚动，拖动逻辑在上面 */
  canvas.addEventListener('mousedown', e => {
    if (e.button === 1) e.preventDefault();
  });
  canvas.addEventListener('auxclick', e => {
    if (e.button === 1) e.preventDefault();
  });

  canvas.addEventListener('dblclick', e => {
    if (e.target.closest && e.target.closest('.zc')) return;
    openPicker();
  });

  /* 双击右下角：放弃手动尺寸，恢复按内容自适应 */
  world.addEventListener('dblclick', e => {
    const grip = e.target.closest ? e.target.closest('.zc-grip') : null;
    if (!grip) return;
    const cardEl = grip.closest('.zc');
    const card = cardEl ? cardById(cardEl.dataset.id) : null;
    if (!card) return;
    e.preventDefault();
    e.stopPropagation();
    card.auto = true;
    fitCardHeight(card, cardEl);
    refreshLinks();
    scheduleSave();
    showToast('已恢复自动高度');
  });

  /* ================= 条目抽屉 ================= */
  function isPickerOpen() {
    return picker.classList.contains('show');
  }

  function syncPickerFilters() {
    pkCat.value = pickerCat;
    pkYear.value = pickerYear;
    pkExcerpt.classList.toggle('on', pickerExcerpt);
    pkExcerpt.setAttribute('aria-pressed', pickerExcerpt ? 'true' : 'false');
    pkUnused.classList.toggle('on', pickerUnused);
    pkUnused.setAttribute('aria-pressed', pickerUnused ? 'true' : 'false');
  }

  /* 下拉选项只在条目加载后生成一次：分类按数量排序，年份倒序 */
  function buildPickerOptions() {
    const catCount = new Map();
    const years = new Set();
    entries.forEach(e => {
      (e.categories || []).forEach(c => catCount.set(c, (catCount.get(c) || 0) + 1));
      const y = String(e.date || '').slice(0, 4);
      if (/^\d{4}$/.test(y)) years.add(y);
    });
    const cats = Array.from(catCount.entries())
      .sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0]), 'zh'));
    pkCat.innerHTML = '<option value="">全部分类</option>' +
      cats.map(([c, n]) => '<option value="' + esc(c) + '">' + esc(c) + '（' + n + '）</option>').join('');
    const ys = Array.from(years).sort().reverse();
    pkYear.innerHTML = '<option value="">全部年份</option>' +
      ys.map(y => '<option value="' + y + '">' + y + '</option>').join('');
  }

  function pickerFilter() {
    const q = pickerQuery.trim().toLowerCase();
    const idMatch = q.match(/^#(\d+)/);
    const onCanvas = pickerUnused ? new Set(state.cards.map(c => c.entryId)) : null;
    return entries.filter(e => {
      if (pickerCat && !(e.categories || []).includes(pickerCat)) return false;
      if (pickerYear && String(e.date || '').slice(0, 4) !== pickerYear) return false;
      if (pickerExcerpt && !e.is_excerpt) return false;
      if (onCanvas && onCanvas.has(e.id)) return false;
      if (!q) return true;
      if (idMatch) return e.id === Number(idMatch[1]);
      const dateStr = String(e.date || '');
      return e.content.toLowerCase().includes(q) ||
        (e.categories || []).some(cat => String(cat).toLowerCase().includes(q)) ||
        dateStr.includes(q) ||
        dateStr.includes(q.replace(/\./g, '-'));
    });
  }

  function openPicker() {
    if (isSettingsOpen()) closeSettings();
    pickerQuery = '';
    pickerSearch.value = '';
    pickerCat = '';
    pickerYear = '';
    pickerExcerpt = false;
    pickerUnused = false;
    syncPickerFilters();
    renderPicker(true);
    picker.classList.add('show');
    mask.classList.add('show');
    setTimeout(() => { try { pickerSearch.focus(); } catch (err) { /* 忽略 */ } }, 80);
  }

  function closePicker() {
    picker.classList.remove('show');
    if (!isSettingsOpen()) mask.classList.remove('show');
    try { pickerSearch.blur(); } catch (err) { /* 忽略 */ }
  }

  /* reset=true：筛选/搜索变了，从第一页重新渲染并回到顶部；
     reset=false：保留滚动位置，只用于「加载更多」和局部刷新。 */
  function renderPicker(reset) {
    if (reset) {
      pickerShown = PICK_PAGE;
      pickerList.scrollTop = 0;
    }
    const matched = pickerFilter();
    const shown = matched.slice(0, pickerShown);
    const scrollTop = pickerList.scrollTop;
    const used = new Set(state.cards.map(c => c.entryId));

    let html = '';
    if (!shown.length) {
      html = '<div class="zp-none">' +
        (entries.length ? '没有匹配的条目' : '条目库还没加载出来') + '</div>';
    } else {
      html = shown.map(e => {
        const onCanvas = used.has(e.id);
        const snippet = e.content.length > 64 ? e.content.slice(0, 64) + '…' : e.content;
        const cats = (e.categories || []).slice(0, 2).join(' · ');
        return '<button type="button" class="zp-row' + (onCanvas ? ' used' : '') + '" data-id="' + e.id + '">' +
          '<span class="zp-top"><span class="zp-id">#' + e.id + '</span>' +
          (e.is_excerpt ? '<span class="zp-tag">摘录</span>' : '') +
          '<span class="zp-add">' + (onCanvas ? '定位到画布' : '放到画布') + '</span></span>' +
          '<span class="zp-text">' + esc(snippet) + '</span>' +
          (cats ? '<span class="zp-meta">' + esc(cats) + '</span>' : '') +
          '</button>';
      }).join('');
      if (matched.length > shown.length) {
        html += '<button type="button" class="zp-more">加载更多（已显示 ' +
          shown.length + ' / ' + matched.length + '）</button>';
      }
    }

    pickerList.innerHTML = html;
    pickerList.scrollTop = scrollTop;

    const filtered = pickerQuery.trim() || pickerCat || pickerYear || pickerExcerpt || pickerUnused;
    pickerStat.textContent = (filtered ? '匹配 ' + matched.length + ' 条 · ' : '共 ' + entries.length + ' 条 · ') +
      '画布上 ' + state.cards.length + ' 张';
  }

  pickerList.addEventListener('click', e => {
    if (e.target.closest && e.target.closest('.zp-more')) {
      pickerShown += PICK_PAGE;
      renderPicker(false);
      return;
    }
    const row = e.target.closest ? e.target.closest('.zp-row') : null;
    if (!row) return;
    const entry = entryMap.get(Number(row.dataset.id));
    if (!entry) return;
    const existing = state.cards.find(c => c.entryId === entry.id);
    if (existing) {
      /* 已在画布：关掉抽屉直接跳过去，否则抽屉会挡住刚定位到的卡 */
      closePicker();
      selectCard(existing.id);
      showEntryInReader(existing.entryId);
      focusCard(existing);
      showToast('已定位到画布上的这张卡');
      return;
    }
    addCardForEntry(entry);
    renderPicker(false);
  });

  /* ================= 设置（主题 / 字体，与首页共用 localStorage） ================= */
  const FONT_CLASSES = ['font-sans', 'font-serif', 'font-kai', 'font-system'];
  const FONT_LABEL = {
    sans: '黑体（思源黑体）',
    serif: '宋体（思源宋体）',
    kai: '楷体（霞鹜文楷）',
    system: '系统宋体'
  };

  function fontStackOf(key) {
    switch (key) {
      case 'serif': return '"Noto Serif SC", "SimSun", "宋体", serif';
      case 'kai': return '"LXGW WenKai", "KaiTi", "楷体", serif';
      case 'system': return '"SimSun", "宋体", "STSong", serif';
      default: return '"Noto Sans SC", "Microsoft YaHei", sans-serif';
    }
  }

  function isSettingsOpen() {
    return settingsSheet.classList.contains('show');
  }

  function openSettings() {
    if (isPickerOpen()) closePicker();
    settingsSheet.classList.add('show');
    mask.classList.add('show');
  }

  function closeSettings() {
    settingsSheet.classList.remove('show');
    if (!isPickerOpen()) mask.classList.remove('show');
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

  function setFont(key) {
    if (!(key in FONT_LABEL)) return;
    currentFont = key;
    localStorage.setItem('shuqingbu-font', key);
    applyFontClass();
    updateFontUI();
    refitAutoCards(); /* 换字体后行高变了，自动高度要重算 */
    showToast(FONT_LABEL[key] + '字体');
  }

  /* 首帧脚本已经按 localStorage 打过类名，这里只负责把开关和分段控件同步成当前状态 */
  function initAppearance() {
    const savedFont = localStorage.getItem('shuqingbu-font');
    currentFont = savedFont in FONT_LABEL ? savedFont : 'sans';
    applyFontClass();
    updateFontUI();
    updateThemeUI();
  }

  /* ================= 导入 / 导出 ================= */
  function exportGraph() {
    if (!state.cards.length) {
      showToast('画布还是空的');
      return;
    }
    const data = {
      app: 'shuqingbu-zettel',
      version: 1,
      exportedAt: new Date().toISOString(),
      view: {
        x: Math.round(state.view.x),
        y: Math.round(state.view.y),
        k: Number(state.view.k.toFixed(3))
      },
      cards: state.cards.map(c => {
        const out = {
          id: c.id,
          entryId: c.entryId,
          x: Math.round(c.x),
          y: Math.round(c.y),
          w: Math.round(c.w),
          h: Math.round(c.h),
          z: c.z,
          auto: c.auto !== false
        };
        if (c.note) out.note = c.note;
        if (c.noteOpen) out.noteOpen = true;
        return out;
      }),
      links: state.links.map(l => ({ id: l.id, a: l.a, b: l.b, dir: l.dir }))
    };

    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = '抒情簿-卡片图-' + new Date().toISOString().slice(0, 10) + '.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    showToast('已导出 ' + state.cards.length + ' 张卡片、' + state.links.length + ' 条连线');
  }

  async function importGraph(file) {
    try {
      const text = await file.text();
      const raw = JSON.parse(text);
      if (!raw || !Array.isArray(raw.cards)) throw new Error('bad format');

      if (state.cards.length && !window.confirm(
        '导入会替换当前画布上的 ' + state.cards.length + ' 张卡片，继续？'
      )) return;

      const hadView = raw.view && isFinite(Number(raw.view.k));
      pushHistory('导入卡片图');
      state = normalizeGraph(raw);
      zTop = state.cards.reduce((m, c) => Math.max(m, c.z || 0), 0);
      renderAll();
      applyView();
      if (!hadView && state.cards.length) fitView();
      scheduleSave();
      if (isPickerOpen()) renderPicker(false);
      showToast('已导入 ' + state.cards.length + ' 张卡片、' + state.links.length + ' 条连线');
    } catch (err) {
      console.warn('导入失败:', err);
      showToast('导入失败：不是有效的卡片图文件');
    } finally {
      fileInput.value = '';
    }
  }

  /* ================= 工具条 ================= */
  function updateDirBtn() {
    dirBtn.textContent = dirMode ? '连线：单向' : '连线：无向';
    dirBtn.classList.toggle('on', dirMode);
    dirBtn.setAttribute('aria-pressed', dirMode ? 'true' : 'false');
  }

  function bindUI() {
    document.getElementById('backBtn').onclick = () => {
      const id = currentReadingId;
      window.location.href = 'index.html' + (id ? '?entry=' + id : '');
    };

    document.getElementById('addBtn').onclick = openPicker;
    document.getElementById('pickerClose').onclick = closePicker;
    document.getElementById('pickerDone').onclick = closePicker;
    mask.onclick = () => {
      if (isPickerOpen()) closePicker();
      else if (isSettingsOpen()) closeSettings();
    };
    pickerSearch.addEventListener('input', () => {
      pickerQuery = pickerSearch.value;
      renderPicker(true);
    });

    pkCat.onchange = () => { pickerCat = pkCat.value; renderPicker(true); };
    pkYear.onchange = () => { pickerYear = pkYear.value; renderPicker(true); };
    pkExcerpt.onclick = () => {
      pickerExcerpt = !pickerExcerpt;
      syncPickerFilters();
      renderPicker(true);
    };
    pkUnused.onclick = () => {
      pickerUnused = !pickerUnused;
      syncPickerFilters();
      renderPicker(true);
    };

    if (undoBtn) undoBtn.onclick = undo;

    document.getElementById('setBtn').onclick = openSettings;
    document.getElementById('setClose').onclick = closeSettings;
    document.getElementById('setDone').onclick = closeSettings;
    document.getElementById('themeItem').onclick = toggleTheme;
    document.querySelectorAll('#segFont [data-f]').forEach(b => {
      b.onclick = () => setFont(b.dataset.f);
    });

    dirBtn.onclick = () => {
      dirMode = !dirMode;
      updateDirBtn();
      showToast(dirMode ? '新连线将画成单向箭头' : '新连线将画成无向线');
    };

    document.getElementById('fitBtn').onclick = fitView;

    document.getElementById('importBtn').onclick = () => fileInput.click();
    document.getElementById('exportBtn').onclick = exportGraph;
    fileInput.addEventListener('change', () => {
      const file = fileInput.files && fileInput.files[0];
      if (file) importGraph(file);
    });

    linkDirBtn.onclick = () => {
      const link = state.links.find(l => l.id === selectedLink);
      if (!link) return;
      pushHistory('改连线方向');
      link.dir = link.dir === 0 ? 1 : (link.dir === 1 ? -1 : 0);
      refreshLinks();
      updateLinkBar();
      scheduleSave();
    };
    document.getElementById('linkDelBtn').onclick = () => {
      if (selectedLink) deleteLink(selectedLink);
    };
    document.getElementById('linkXBtn').onclick = clearSelection;

    document.addEventListener('keydown', e => {
      const tag = e.target && e.target.tagName;
      const typing = tag === 'INPUT' || tag === 'TEXTAREA';

      if (e.key === 'Escape') {
        if (isPickerOpen()) closePicker();
        else if (isSettingsOpen()) closeSettings();
        else if (tag === 'TEXTAREA') e.target.blur();
        else clearSelection();
        return;
      }

      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && (e.key === 'z' || e.key === 'Z')) {
        if (typing) return; /* 输入框里保留浏览器原生撤销 */
        e.preventDefault();
        undo();
        return;
      }

      if (typing) return;
      if ((e.key === 'Delete' || e.key === 'Backspace') && selectedLink) {
        e.preventDefault();
        deleteLink(selectedLink);
      }
    });

    window.addEventListener('pagehide', commit);
    window.addEventListener('beforeunload', commit);
  }

  /* ================= 启动 ================= */
  async function init() {
    bindUI();
    try {
      const res = await fetch('data/entries.json');
      const data = await res.json();
      entries = Array.isArray(data) ? data : (data && data.entries ? data.entries : []);
      entries.forEach(e => { e.id = Number(e.id); });
    } catch (err) {
      console.warn('条目加载失败，卡片将显示为缺失:', err);
      entries = [];
    }
    entryMap = new Map(entries.map(e => [e.id, e]));
    buildPickerOptions();
    initSplit();
    initAppearance();
    updateUndoBtn();

    state = loadGraph();
    zTop = state.cards.reduce((m, c) => Math.max(m, c.z || 0), 0);
    renderAll();
    applyView();
    updateDirBtn();

    /* 字体晚于首帧就绪时，按真实字形再量一次，避免高度偏小出现滚动条 */
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(refitAutoCards).catch(() => {});
    }
  }

  init();
})();
