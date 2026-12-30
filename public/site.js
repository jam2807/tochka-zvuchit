// Small enhancements for the public landing page: snippet tabs + copy buttons.
(function () {
  'use strict';

  var tabs = Array.prototype.slice.call(document.querySelectorAll('.tab-btn[data-tab]'));
  var panels = Array.prototype.slice.call(document.querySelectorAll('.snippet[data-panel]'));

  function selectTab(name) {
    tabs.forEach(function (btn) {
      btn.setAttribute('aria-selected', btn.getAttribute('data-tab') === name ? 'true' : 'false');
    });
    panels.forEach(function (panel) {
      if (panel.getAttribute('data-panel') === name) panel.removeAttribute('hidden');
      else panel.setAttribute('hidden', '');
    });
  }

  tabs.forEach(function (btn) {
    btn.addEventListener('click', function () {
      selectTab(btn.getAttribute('data-tab'));
    });
  });

  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try {
      ok = document.execCommand('copy');
    } catch (e) {
      ok = false;
    }
    document.body.removeChild(ta);
    return ok;
  }

  document.querySelectorAll('[data-copy]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var panel = btn.closest('.snippet');
      var code = panel ? panel.querySelector('code') : null;
      if (!code) return;
      var text = code.textContent || '';
      var old = btn.textContent;
      var done = function (ok) {
        btn.textContent = ok ? 'Скопировано' : 'Не удалось скопировать';
        window.setTimeout(function () {
          btn.textContent = old;
        }, 1800);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(fallbackCopy(text)); });
      } else {
        done(fallbackCopy(text));
      }
    });
  });
})();
