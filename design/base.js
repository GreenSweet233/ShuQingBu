/* 共享数据层：五个方案通用 */
(function () {
  var SQ = window.SQ = {};

  SQ.entries = [];
  SQ.cats = [];
  SQ.counts = {};
  SQ.favs = new Set(JSON.parse(localStorage.getItem('sq-favs') || '[]'));

  SQ.persist = function () {
    localStorage.setItem('sq-favs', JSON.stringify(Array.from(SQ.favs)));
  };

  SQ.isFav = function (id) { return SQ.favs.has(id); };

  SQ.toggleFav = function (id) {
    if (SQ.favs.has(id)) SQ.favs.delete(id); else SQ.favs.add(id);
    SQ.persist();
    return SQ.favs.has(id);
  };

  SQ.esc = function (s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };

  SQ.yearOf = function (e) { return (e.date || '').slice(0, 4) || '未标注'; };

  SQ.dayOf = function (e) {
    var p = (e.date || '').split('-');
    return p.length > 1 ? p.slice(1).join('.') : '';
  };

  SQ.load = function () {
    return fetch('../data/entries.json')
      .then(function (r) { return r.json(); })
      .then(function (d) {
        SQ.entries = d;
        var m = {};
        d.forEach(function (e) {
          (e.categories || []).forEach(function (c) { m[c] = (m[c] || 0) + 1; });
        });
        SQ.counts = m;
        SQ.cats = Object.keys(m).sort(function (a, b) { return m[b] - m[a]; });
        return d;
      });
  };

  SQ.initTheme = function (fallbackLight) {
    var saved = localStorage.getItem('sq-theme');
    var light = saved ? saved === 'light' : !!fallbackLight;
    document.documentElement.classList.toggle('light', light);
    return light;
  };

  SQ.toggleTheme = function () {
    var light = document.documentElement.classList.toggle('light');
    localStorage.setItem('sq-theme', light ? 'light' : 'dark');
    return light;
  };

  SQ.pad = function (n) { return n < 10 ? '0' + n : String(n); };
})();
