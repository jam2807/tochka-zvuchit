(function () {
  'use strict';
  var API_BASE = String(window.TZ_API_BASE || '').replace(/\/+$/, '');
  var body = document.getElementById('tracksBody');
  var status = document.getElementById('tracksStatus');
  var updatedAt = document.getElementById('updatedAt');

  function el(tag, text) {
    var n = document.createElement(tag);
    if (text != null) n.textContent = String(text);
    return n;
  }

  function link(href, text) {
    var a = el('a', text);
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    return a;
  }

  function render(data) {
    var tracks = Array.isArray(data.tracks) ? data.tracks : [];
    body.textContent = '';
    if (!tracks.length) {
      status.textContent = 'Список треков пока пуст.';
      return;
    }
    tracks.forEach(function (t) {
      var tr = el('tr');
      tr.appendChild(el('td', t.artist || '—'));
      tr.appendChild(el('td', t.title || '—'));
      var lic = el('td');
      if (t.licenseUrl) lic.appendChild(link(t.licenseUrl, t.license || 'лицензия'));
      else lic.textContent = t.license || '—';
      tr.appendChild(lic);
      var src = el('td');
      if (t.sourceUrl) src.appendChild(link(t.sourceUrl, t.source || 'источник'));
      else src.textContent = t.source || '—';
      tr.appendChild(src);
      body.appendChild(tr);
    });
    status.textContent = 'Всего треков: ' + tracks.length + '.';
    if (data.updatedAt) {
      var d = new Date(data.updatedAt);
      if (!isNaN(d.getTime())) updatedAt.textContent = 'Манифест обновлён: ' + d.toLocaleString('ru-RU');
    }
  }

  fetch(API_BASE + '/api/credits', { cache: 'no-store' })
    .then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    })
    .then(render)
    .catch(function () {
      status.textContent = 'Не удалось загрузить список треков. Попробуйте обновить страницу позже.';
    });
})();
