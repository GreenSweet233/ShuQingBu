const DATA_URL = 'data/sentiment.json?_=' + Date.now();
const ENTRIES_URL = 'data/entries.json?_=' + Date.now();

const TIERS = [
  { v: 3, name: '极明亮' },
  { v: 2, name: '明亮' },
  { v: 1, name: '微亮' },
  { v: -1, name: '微凉' },
  { v: -2, name: '沉暗' },
  { v: -3, name: '极沉暗' },
];

let lex = [];
let scored = [];
let contentOf = {};
let currentView = 'dict';

function esc(s) {
  return String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

function fmt(v) {
  const n = Math.abs(v) % 1 === 0 ? Math.abs(v) : Math.abs(v).toFixed(1);
  return (v < 0 ? '\u2212' : '+') + n;
}

function snippet(text, len) {
  const t = String(text).replace(/[\s\u3000]+/g, ' ').trim();
  return t.length > len ? t.slice(0, len) + '…' : t;
}

function openEntry(id) {
  if (!id) return;
  localStorage.setItem('focus-entry', String(id));
  window.location.href = 'index.html';
}

/* ================= 词典视图 ================= */
function renderDict() {
  const box = document.getElementById('view');
  let html = '';
  TIERS.forEach(tier => {
    const pool = lex.filter(w => w.v === tier.v);
    if (!pool.length) return;
    html += '<div class="tier-head">' +
      '<span class="tier-name">' + tier.name + '</span>' +
      '<span class="tier-num">' + fmt(tier.v) + '　' + pool.length + ' 词</span>' +
      '</div>';
    pool.forEach(w => {
      const eg = w.ex && w.ex.length ? contentOf[w.ex[0]] : '';
      html += '<button class="word" data-id="' + ((w.ex && w.ex[0]) || '') + '">' +
        '<span class="word-name">' + esc(w.w) + '</span>' +
        '<span class="word-count">' + w.n + ' 次</span>' +
        (eg ? '<span class="word-eg">' + esc(snippet(eg, 30)) + '</span>' : '') +
        '</button>';
    });
  });
  box.innerHTML = html || '<div class="empty">暂无数据</div>';
}

/* ================= 排序视图 ================= */
function renderRank(dark) {
  const box = document.getElementById('view');
  const pool = scored
    .filter(s => (dark ? s.v < 0 : s.v > 0))
    .sort((a, b) => (dark ? a.v - b.v : b.v - a.v))
    .slice(0, 40);

  if (!pool.length) {
    box.innerHTML = '<div class="empty">暂无条目</div>';
    return;
  }

  box.innerHTML = pool.map(s => (
    '<button class="entry" data-id="' + s.id + '">' +
      '<div class="entry-head"><span>#' + s.id + '</span><span>' + fmt(s.v) + '</span></div>' +
      '<div class="entry-txt">' + esc(contentOf[s.id] || '') + '</div>' +
    '</button>'
  )).join('');
}

function render() {
  if (currentView === 'dict') renderDict();
  else renderRank(currentView === 'dark');
}

/* ================= 初始化 ================= */
function bindTabs() {
  const tabs = document.querySelectorAll('.tab');
  tabs.forEach(t => {
    t.onclick = () => {
      if (t.classList.contains('on')) return;
      tabs.forEach(x => x.classList.remove('on'));
      t.classList.add('on');
      currentView = t.dataset.view;
      render();
      window.scrollTo(0, 0);
    };
  });
}

function bindClick() {
  document.getElementById('view').addEventListener('click', e => {
    const el = e.target.closest('[data-id]');
    if (el) openEntry(el.dataset.id);
  });
}

async function init() {
  bindTabs();
  bindClick();
  document.getElementById('backBtn').onclick = () => { window.location.href = 'index.html'; };

  try {
    const [d, e] = await Promise.all([
      fetch(DATA_URL).then(r => r.json()),
      fetch(ENTRIES_URL).then(r => r.json()),
    ]);
    lex = d.words || [];
    scored = d.entries || [];
    const entries = Array.isArray(e) ? e : (e.entries || []);
    entries.forEach(x => { contentOf[x.id] = x.content; });

    const m = d.meta || {};
    document.getElementById('lede').textContent =
      m.entries + ' 条记录，' + m.words + ' 个情感词　｜　均值 ' + fmt(m.mean) +
      '　｜　明亮 ' + (m.dist ? m.dist['正'] : 0) +
      '　中性 ' + (m.dist ? m.dist['中性'] : 0) +
      '　沉暗 ' + (m.dist ? m.dist['负'] : 0);

    render();
  } catch (err) {
    console.error('加载失败:', err);
    document.getElementById('view').innerHTML = '<div class="empty">数据加载失败</div>';
  }
}

init();
