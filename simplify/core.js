/* 三个方案共用：数据 / 筛选 / 渲染 / 键盘 */
(function () {
  var A = window.APP = {};

  A.entries = [];
  A.cats = [];
  A.counts = {};
  A.favs = new Set(JSON.parse(localStorage.getItem('sq2-favs') || '[]'));
  A.state = { cat: '', favOnly: false, excerptOnly: false, q: '', view: 'card', i: 0 };
  A.list = [];
  A.onChange = null;

  A.esc = function (s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };

  A.load = function () {
    return fetch('../data/entries.json')
      .then(function (r) { return r.json(); })
      .then(function (d) {
        A.entries = d;
        var m = {};
        d.forEach(function (e) {
          (e.categories || []).forEach(function (c) { m[c] = (m[c] || 0) + 1; });
        });
        A.counts = m;
        A.cats = Object.keys(m).sort(function (a, b) { return m[b] - m[a]; });
        A.compute();
        A.render();
        if (A.onChange) A.onChange();
        return d;
      });
  };

  A.filterCount = function () {
    var s = A.state, n = 0;
    if (s.cat) n++;
    if (s.favOnly) n++;
    if (s.excerptOnly) n++;
    if (s.q.trim()) n++;
    return n;
  };

  A.compute = function () {
    var s = A.state;
    var kw = s.q.trim().toLowerCase();
    A.list = A.entries.filter(function (e) {
      if (s.cat && e.categories.indexOf(s.cat) < 0) return false;
      if (s.favOnly && !A.favs.has(e.id)) return false;
      if (s.excerptOnly && !e.is_excerpt) return false;
      if (kw && e.content.toLowerCase().indexOf(kw) < 0) return false;
      return true;
    });
    if (s.i >= A.list.length || s.i < 0) s.i = 0;
  };

  A.set = function (patch) {
    var refilter = false;
    ['cat', 'favOnly', 'excerptOnly', 'q'].forEach(function (k) {
      if (k in patch) refilter = true;
    });
    Object.keys(patch).forEach(function (k) { A.state[k] = patch[k]; });
    A.compute();
    if (refilter) A.state.i = 0;
    A.render();
    if (A.onChange) A.onChange();
  };

  A.clear = function () {
    var input = document.getElementById('searchInput');
    if (input) input.value = '';
    A.set({ cat: '', favOnly: false, excerptOnly: false, q: '' });
  };

  A.toggleFav = function (id) {
    if (A.favs.has(id)) A.favs.delete(id); else A.favs.add(id);
    localStorage.setItem('sq2-favs', JSON.stringify(Array.from(A.favs)));
    A.render();
    if (A.onChange) A.onChange();
  };

  A.render = function () {
    var s = A.state;
    var card = document.getElementById('cardView');
    var list = document.getElementById('listView');
    if (!card || !list) return;

    if (s.view === 'list') {
      card.style.display = 'none';
      list.style.display = 'flex';
      A.renderList();
      return;
    }

    card.style.display = 'flex';
    list.style.display = 'none';

    var empty = document.getElementById('emptyState');
    var content = document.getElementById('entryContent');
    var meta = document.getElementById('entryMeta');
    var e = A.list[s.i];

    if (!e) {
      if (empty) empty.style.display = 'flex';
      if (content) content.textContent = '';
      if (meta) meta.innerHTML = '';
      A.renderFavBtn();
      return;
    }
    if (empty) empty.style.display = 'none';
    content.innerHTML = '<div class="entry-num">#' + e.id + '（' + (s.i + 1) + '/' + A.list.length + '）</div>' + A.esc(e.content);

    var html = '';
    if (e.date) html += '<span class="date">' + A.esc(e.date) + '</span>';
    if (e.is_excerpt) html += '<span class="tag excerpt">摘录</span>';
    (e.categories || []).forEach(function (c) { html += '<span class="tag">' + A.esc(c) + '</span>'; });
    meta.innerHTML = html;

    A.renderFavBtn();
    if (s.view === 'card') {
      var c = document.getElementById('cardView');
      c.scrollTop = 0;
    }
  };

  A.renderFavBtn = function () {
    var btn = document.getElementById('favBtn');
    if (!btn) return;
    var e = A.list[A.state.i];
    var on = e && A.favs.has(e.id);
    btn.textContent = on ? '已收集' : '收集';
    btn.className = on ? 'action-btn faved' : 'action-btn';
  };

  A.renderList = function () {
    var box = document.getElementById('listView');
    box.innerHTML = A.list.map(function (e, i) {
      var cats = (e.categories || []).map(function (c) { return '<span>' + A.esc(c) + '</span>'; }).join('');
      var fav = A.favs.has(e.id) ? '已收集' : '收';
      var text = e.content.length > 100 ? e.content.slice(0, 100) + '…' : e.content;
      var active = i === A.state.i ? ' active' : '';
      return '<div class="list-item' + active + '" data-idx="' + i + '">' +
        '<div class="item-date">#' + e.id + ' · ' + (e.date || '无日期') + (e.is_excerpt ? ' · 摘录' : '') + '</div>' +
        '<div>' + A.esc(text) + '</div>' +
        '<div class="item-cats">' + cats + '</div>' +
        '<span class="item-fav' + (A.favs.has(e.id) ? ' on' : '') + '" data-fav="' + e.id + '">' + fav + '</span>' +
        '</div>';
    }).join('');
    var act = box.querySelector('.list-item.active');
    if (act) act.scrollIntoView({ block: 'nearest' });
    A.renderFavBtn();
  };

  A.go = function (d) {
    if (!A.list.length) return;
    A.state.i = (A.state.i + d + A.list.length) % A.list.length;
    A.render();
    if (A.state.view === 'list') {
      A.renderList();
    }
  };

  A.random = function () {
    if (!A.list.length) return;
    A.state.i = Math.floor(Math.random() * A.list.length);
    A.render();
    if (A.state.view === 'list') A.renderList();
  };

  A.jumpTo = function (id) {
    var idx = -1;
    A.list.forEach(function (e, i) { if (e.id === id) idx = i; });
    if (idx < 0) {
      A.state.cat = '';
      A.state.favOnly = false;
      A.state.excerptOnly = false;
      A.state.q = '';
      A.compute();
      A.list.forEach(function (e, i) { if (e.id === id) idx = i; });
    }
    if (idx < 0) return false;
    A.state.i = idx;
    A.state.view = 'card';
    A.render();
    if (A.onChange) A.onChange();
    return true;
  };

  A.bind = function () {
    var prev = document.getElementById('prevBtn');
    var next = document.getElementById('nextBtn');
    var rand = document.getElementById('randomBtn');
    var fav = document.getElementById('favBtn');

    if (prev) prev.onclick = function () { A.go(-1); };
    if (next) next.onclick = function () { A.go(1); };
    if (rand) rand.onclick = A.random;
    if (fav) fav.onclick = function () {
      var e = A.list[A.state.i];
      if (e) A.toggleFav(e.id);
    };

    var list = document.getElementById('listView');
    if (list) {
      list.addEventListener('click', function (ev) {
        var f = ev.target.closest('[data-fav]');
        if (f) {
          ev.stopPropagation();
          A.toggleFav(Number(f.dataset.fav));
          return;
        }
        var item = ev.target.closest('.list-item');
        if (!item) return;
        A.state.i = Number(item.dataset.idx);
        A.set({ view: 'card' });
      });
    }

    document.addEventListener('keydown', function (ev) {
      if (ev.target.tagName === 'INPUT') return;
      if (ev.key === 'ArrowLeft') A.go(-1);
      if (ev.key === 'ArrowRight') A.go(1);
      if (ev.key === ' ') { ev.preventDefault(); A.random(); }
      if (ev.key === 'f' || ev.key === 'F') {
        var e = A.list[A.state.i];
        if (e) A.toggleFav(e.id);
      }
      if (ev.key === 'Escape') {
        var sheet = document.querySelector('.sheet.show');
        var pop = document.querySelector('.pop.show');
        if (sheet) sheet.classList.remove('show');
        if (pop) pop.classList.remove('show');
        var mask = document.querySelector('.mask.show');
        if (mask) mask.classList.remove('show');
      }
    });
  };

  A.bindSearch = function (autoList) {
    var input = document.getElementById('searchInput');
    if (!input) return;
    input.addEventListener('input', function () {
      var v = input.value;
      if (autoList) {
        if (v.trim() && A.state.view === 'card') A.set({ q: v, view: 'list' });
        else if (!v.trim() && A.state.view === 'list') A.set({ q: v, view: 'card' });
        else A.set({ q: v });
      } else {
        A.set({ q: v });
      }
    });
    input.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Enter') return;
      var v = input.value.trim();
      if (v.charAt(0) !== '#') return;
      var id = parseInt(v.slice(1), 10);
      if (isNaN(id)) return;
      if (A.jumpTo(id)) {
        input.value = '';
      } else {
        A.toast('未找到 #' + id);
      }
    });
  };

  A.toast = function (msg) {
    var el = document.getElementById('toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.classList.remove('show'); }, 1800);
  };

  A.bindSheet = function (openBtn, sheet, mask) {
    function open() {
      sheet.classList.add('show');
      if (mask) mask.classList.add('show');
    }
    function close() {
      sheet.classList.remove('show');
      if (mask) mask.classList.remove('show');
    }
    if (openBtn) openBtn.onclick = open;
    if (mask) mask.onclick = close;
    var c = sheet.querySelector('[data-close]');
    if (c) c.onclick = close;
    return { open: open, close: close };
  };
})();
