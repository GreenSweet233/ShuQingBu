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
  const DEFAULT_W = 280;
  const DEFAULT_H = 200;
  const MIN_K = 0.3;
  const MAX_K = 2.5;
  const NS = 'http://www.w3.org/2000/svg';
  const PICK_LIMIT = 80;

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

  /* ================= 小工具 ================= */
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

  function showToast(msg) {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add('show');
    clearTimeout(toastEl._timer);
    toastEl._timer = setTimeout(() => toastEl.classList.remove('show'), 2200);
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
      cards.push({
        id: id,
        entryId: isNaN(entryId) ? -1 : entryId,
        x: x, y: y, w: w, h: h,
        z: Math.round(num(c.z, i + 1))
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

    const grip = document.createElement('span');
    grip.className = 'zc-grip';
    grip.title = '拖动改变大小';
    el.appendChild(grip);

    return { el: el, card: card };
  }

  function renderCards() {
    cardViews.forEach(v => v.el.remove());
    cardViews.clear();
    state.cards.forEach(card => {
      const view = buildCard(card);
      world.appendChild(view.el);
      cardViews.set(card.id, view);
    });
    updateStats();
    updateEmpty();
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
    /* 可视区实在放不下（比如放大到 2.5 倍、屏幕只有 144 个世界像素宽）：
       逐张错开一点，至少保持在世界范围内。 */
    const step = (state.cards.length % 6) * 26;
    return {
      x: clamp(Math.round(cx - w / 2 + step), 8, WORLD - w - 8),
      y: clamp(Math.round(cy - h / 2 + step), 8, WORLD - h - 8)
    };
  }

  function addCardForEntry(entry) {
    if (!entry) return null;
    const existing = state.cards.find(c => c.entryId === entry.id);
    if (existing) {
      focusCard(existing);
      showToast('这张条目已经在画布上了');
      return existing;
    }
    const pos = findPlace(DEFAULT_W, DEFAULT_H);
    const card = {
      id: uid('c'),
      entryId: entry.id,
      x: pos.x,
      y: pos.y,
      w: DEFAULT_W,
      h: DEFAULT_H,
      z: ++zTop
    };
    state.cards.push(card);
    const view = buildCard(card);
    world.appendChild(view.el);
    cardViews.set(card.id, view);
    selectCard(card.id);
    refreshLinks();
    updateStats();
    updateEmpty();
    scheduleSave();
    if (!localStorage.getItem(HINT_KEY)) {
      localStorage.setItem(HINT_KEY, '1');
      showToast('卡片边缘的小圆点拖到另一张卡，就能连线');
    }
    return card;
  }

  function closeCard(id) {
    const card = cardById(id);
    if (!card) return;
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
    if (isPickerOpen()) renderPicker();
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
    state.links.push({ id: uid('l'), a: aId, b: bId, dir: directed ? 1 : 0 });
    refreshLinks();
    updateStats();
    scheduleSave();
  }

  function deleteLink(id) {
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

  /* 连线命中：点击选中 */
  linkLayer.addEventListener('pointerdown', e => {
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
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    if (e.target.closest && e.target.closest('.zc')) return;

    const hit = e.target.closest ? e.target.closest('.zt-link-hit') : null;
    if (hit) return; /* 交给 linkLayer 的选择逻辑，不进入平移 */

    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }

    if (pointers.size === 1) {
      panBase = {
        x: e.clientX,
        y: e.clientY,
        vx: state.view.x,
        vy: state.view.y,
        moved: false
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
      const tapped = panBase && !panBase.moved;
      panBase = null;
      pinchBase = null;
      canvas.classList.remove('panning');
      if (tapped) clearSelection();
      scheduleSave();
    } else if (pointers.size === 1) {
      const p = Array.from(pointers.values())[0];
      panBase = { x: p.x, y: p.y, vx: state.view.x, vy: state.view.y, moved: true };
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

  canvas.addEventListener('dblclick', e => {
    if (e.target.closest && e.target.closest('.zc')) return;
    openPicker();
  });

  /* ================= 条目抽屉 ================= */
  function isPickerOpen() {
    return picker.classList.contains('show');
  }

  function openPicker() {
    pickerQuery = '';
    pickerSearch.value = '';
    renderPicker();
    picker.classList.add('show');
    mask.classList.add('show');
    setTimeout(() => { try { pickerSearch.focus(); } catch (err) { /* 忽略 */ } }, 80);
  }

  function closePicker() {
    picker.classList.remove('show');
    mask.classList.remove('show');
    try { pickerSearch.blur(); } catch (err) { /* 忽略 */ }
  }

  function renderPicker() {
    const q = pickerQuery.trim().toLowerCase();
    let matched;
    const idMatch = q.match(/^#(\d+)/);
    if (idMatch) {
      const id = Number(idMatch[1]);
      matched = entries.filter(e => e.id === id);
    } else if (q) {
      matched = entries.filter(e =>
        e.content.toLowerCase().includes(q) ||
        (e.categories || []).some(cat => String(cat).toLowerCase().includes(q))
      );
    } else {
      matched = entries;
    }

    const shown = matched.slice(0, PICK_LIMIT);
    const scrollTop = pickerList.scrollTop;

    if (!shown.length) {
      pickerList.innerHTML = '<div class="zp-none">' +
        (q ? '没有匹配的条目' : '条目库还没加载出来') + '</div>';
    } else {
      pickerList.innerHTML = shown.map(e => {
        const used = state.cards.some(c => c.entryId === e.id);
        const snippet = e.content.length > 64 ? e.content.slice(0, 64) + '…' : e.content;
        const cats = (e.categories || []).slice(0, 2).join(' · ');
        return '<button type="button" class="zp-row' + (used ? ' used' : '') + '" data-id="' + e.id + '">' +
          '<span class="zp-top"><span class="zp-id">#' + e.id + '</span>' +
          (e.is_excerpt ? '<span class="zp-tag">摘录</span>' : '') +
          '<span class="zp-add">' + (used ? '已在画布' : '放到画布') + '</span></span>' +
          '<span class="zp-text">' + esc(snippet) + '</span>' +
          (cats ? '<span class="zp-meta">' + esc(cats) + '</span>' : '') +
          '</button>';
      }).join('');
    }

    pickerList.scrollTop = scrollTop;

    let stat = (q ? '匹配 ' + matched.length + ' 条 · ' : '共 ' + entries.length + ' 条 · ') +
      '画布上 ' + state.cards.length + ' 张';
    if (matched.length > PICK_LIMIT) stat += ' · 仅显示前 ' + PICK_LIMIT + ' 条';
    pickerStat.textContent = stat;
  }

  pickerList.addEventListener('click', e => {
    const row = e.target.closest ? e.target.closest('.zp-row') : null;
    if (!row) return;
    const entry = entryMap.get(Number(row.dataset.id));
    if (!entry) return;
    addCardForEntry(entry);
    renderPicker();
  });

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
      cards: state.cards.map(c => ({
        id: c.id,
        entryId: c.entryId,
        x: Math.round(c.x),
        y: Math.round(c.y),
        w: Math.round(c.w),
        h: Math.round(c.h),
        z: c.z
      })),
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
      state = normalizeGraph(raw);
      zTop = state.cards.reduce((m, c) => Math.max(m, c.z || 0), 0);
      renderAll();
      applyView();
      if (!hadView && state.cards.length) fitView();
      scheduleSave();
      if (isPickerOpen()) renderPicker();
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
      window.location.href = 'index.html';
    };

    document.getElementById('addBtn').onclick = openPicker;
    document.getElementById('pickerClose').onclick = closePicker;
    document.getElementById('pickerDone').onclick = closePicker;
    mask.onclick = closePicker;
    pickerSearch.addEventListener('input', () => {
      pickerQuery = pickerSearch.value;
      renderPicker();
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
      if (e.key === 'Escape') {
        if (isPickerOpen()) closePicker();
        else clearSelection();
        return;
      }
      if (e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA')) return;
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

    state = loadGraph();
    zTop = state.cards.reduce((m, c) => Math.max(m, c.z || 0), 0);
    renderAll();
    applyView();
    updateDirBtn();
  }

  init();
})();
