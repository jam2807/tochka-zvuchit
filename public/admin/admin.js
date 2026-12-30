/* Точка Звучит — пульт редакции. No dependencies, token never leaves this browser. */
(function () {
  'use strict';

  var TOKEN_KEY = 'tz_admin_token';
  // Replaced by scripts/set_endpoints.mjs with the Cloudflare Worker origin.
  var DEFAULT_API_BASE = 'https://tochka-zvuchit.jam85.workers.dev';
  if (DEFAULT_API_BASE.indexOf('__TZ_') === 0) DEFAULT_API_BASE = '';
  var API_BASE = String(window.TZ_API_BASE || DEFAULT_API_BASE || '').replace(/\/+$/, '');
  var MONTHS = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
  var DAYPART_SHORT = { morning: 'Утро', day: 'День', evening: 'Вечер', attention: 'Внимание', night: 'Ночь' };
  var DAYPART_ORDER = ['morning', 'day', 'evening', 'attention', 'night'];

  function $(id) { return document.getElementById(id); }

  var loginView = $('loginView');
  var loginForm = $('loginForm');
  var loginToken = $('loginToken');
  var loginRemember = $('loginRemember');
  var loginError = $('loginError');
  var loginSubmit = $('loginSubmit');

  var appView = $('appView');
  var topLivePill = $('topLivePill');
  var topLiveText = $('topLiveText');
  var updatedAtEl = $('updatedAt');
  var btnRefreshTop = $('btnRefreshTop');
  var btnLogout = $('btnLogout');
  var banner = $('banner');

  var statusDot = $('statusDot');
  var modeTitle = $('modeTitle');
  var modeSub = $('modeSub');
  var btnStart = $('btnStart');
  var btnStop = $('btnStop');
  var btnRebuild = $('btnRebuild');
  var btnEmergency = $('btnEmergency');
  var factsList = $('factsList');
  var configNote = $('configNote');

  var nowTitle = $('nowTitle');
  var nowKind = $('nowKind');
  var nowSub = $('nowSub');
  var progressBar = $('progressBar');
  var progressLeft = $('progressLeft');
  var progressRight = $('progressRight');
  var blockItems = $('blockItems');

  var statCapsulesValue = $('statCapsulesValue');
  var statCapsulesSub = $('statCapsulesSub');
  var statCapsulesFoot = $('statCapsulesFoot');
  var statMusicValue = $('statMusicValue');
  var statMusicSub = $('statMusicSub');
  var statMusicFoot = $('statMusicFoot');
  var statGridValue = $('statGridValue');
  var statGridSub = $('statGridSub');
  var statGridFoot = $('statGridFoot');
  var statDispatchValue = $('statDispatchValue');
  var statDispatchSub = $('statDispatchSub');
  var statDispatchFoot = $('statDispatchFoot');

  var upcomingMeta = $('upcomingMeta');
  var upcomingBody = $('upcomingBody');
  var upcomingEmpty = $('upcomingEmpty');
  var listenMeta = $('listenMeta');
  var listenTabArchive = $('listenTabArchive');
  var listenTabUpcoming = $('listenTabUpcoming');
  var listenUpcomingBadge = $('listenUpcomingBadge');
  var listenArchivePane = $('listenArchivePane');
  var listenUpcomingPane = $('listenUpcomingPane');
  var listenKind = $('listenKind');
  var listenPeriod = $('listenPeriod');
  var listenQuery = $('listenQuery');
  var btnListenArchiveRefresh = $('btnListenArchiveRefresh');
  var archiveList = $('archiveList');
  var btnArchiveMore = $('btnArchiveMore');
  var upcomingListenMeta = $('upcomingListenMeta');
  var upcomingScheduledList = $('upcomingScheduledList');
  var btnUpcomingMore = $('btnUpcomingMore');
  var waitingMeta = $('waitingMeta');
  var upcomingWaitingList = $('upcomingWaitingList');
  var listenPlayer = $('listenPlayer');
  var listenPlayerTitle = $('listenPlayerTitle');
  var listenAudio = $('listenAudio');
  var btnListenClose = $('btnListenClose');

  var labMode = $('labMode');
  var labVoiceA = $('labVoiceA');
  var labVoiceB = $('labVoiceB');
  var labVoiceBField = $('labVoiceBField');
  var labRate = $('labRate');
  var labPitch = $('labPitch');
  var labText = $('labText');
  var labTextLabel = $('labTextLabel');
  var labHint = $('labHint');
  var btnLabRun = $('btnLabRun');
  var labStatus = $('labStatus');
  var labResult = $('labResult');
  var labAudio = $('labAudio');
  var labResultMeta = $('labResultMeta');

  var eventsMeta = $('eventsMeta');
  var eventsList = $('eventsList');
  var analysisFormat = $('analysisFormat');
  var analysisFrequency = $('analysisFrequency');
  var btnSaveAnalysis = $('btnSaveAnalysis');
  var analysisMeta = $('analysisMeta');
  var analysisNote = $('analysisNote');

  var modalBackdrop = $('modalBackdrop');
  var modalTitle = $('modalTitle');
  var modalText = $('modalText');
  var modalCancel = $('modalCancel');
  var modalConfirm = $('modalConfirm');
  var toastEl = $('toast');

  var token = '';
  var state = null;
  var skew = 0;
  var busy = false;
  var pollPending = false;
  var lastStatusAt = 0;
  var lastNowItemIdx = -2;
  var itemEls = [];
  var toastTimer = 0;
  var modalResolve = null;

  // Listening room / voice lab state.
  var ARCHIVE_PAGE = 20;
  var UPCOMING_PAGE = 20;
  var listenView = 'archive';
  var archiveItems = [];
  var archiveOffset = 0;
  var archiveTotal = 0;
  var archiveHasMore = false;
  var archiveSeq = 0;
  var archiveLoading = false;
  var upcomingData = null;
  var upcomingScheduledShown = UPCOMING_PAGE;
  var upcomingSeq = 0;
  var activePlayId = null;
  var labPollTimer = 0;
  var labPollToken = 0;
  var labRunning = false;
  var labLastSampleMode = '';
  var listenQueryTimer = 0;
  var LAB_SAMPLES = {
    single: 'Белорусский музей получил в дар работы всемирно известного скульптора. Щедрый презент в канун Нового года получил Музей Марка Шагала в Витебске. Подробнее — на портале Точка.бай.',
    dialogue: 'A: Белорусский музей получил в дар работы всемирно известного скульптора.\nB: Щедрый презент в канун Нового года получил Музей Марка Шагала в Витебске.\nA: Подробнее — на портале Точка.бай.',
  };
  var LAB_HINTS = {
    single: 'Один ведущий прочитает весь текст целиком. Числа и даты можно писать цифрами — edge-tts читает их сам.',
    dialogue: 'Каждая строка — отдельная реплика. Можно начинать строки с «A:» и «B:» или просто чередовать: первая строка — A, вторая — B. От 2 до 6 реплик, всего до 600 знаков.',
  };

  // ------------------------------------------------------------------ utils

  function pad2(n) { return n < 10 ? '0' + n : '' + n; }

  function nowSec() { return Date.now() / 1000 + skew; }

  function minskParts(epoch) {
    var d = new Date((Math.floor(epoch) + 3 * 3600) * 1000);
    return { d: d.getUTCDate(), mo: d.getUTCMonth(), h: d.getUTCHours(), mi: d.getUTCMinutes(), s: d.getUTCSeconds() };
  }

  function fmtClock(epoch, withSeconds) {
    var p = minskParts(epoch);
    return pad2(p.h) + ':' + pad2(p.mi) + (withSeconds ? ':' + pad2(p.s) : '');
  }

  function fmtDateTime(epoch, withSeconds) {
    var p = minskParts(epoch);
    return p.d + ' ' + MONTHS[p.mo] + ', ' + fmtClock(epoch, withSeconds);
  }

  function fmtDur(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    var m = Math.floor(sec / 60);
    var s = sec % 60;
    return m + ':' + pad2(s);
  }

  function fmtSpan(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    var h = Math.floor(sec / 3600);
    var m = Math.round((sec % 3600) / 60);
    if (m === 60) { h += 1; m = 0; }
    if (h > 0) return h + ' ч ' + pad2(m) + ' мин';
    return m + ' мин';
  }

  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = String(text);
    return n;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function safeHttpUrl(value) {
    if (typeof value !== 'string' || !value) return '';
    try {
      var u = new URL(value);
      return u.protocol === 'http:' || u.protocol === 'https:' ? u.href : '';
    } catch (e) {
      return '';
    }
  }

  function capsuleKindLabel(kind) {
    if (kind === 'digest') return 'Дайджест';
    if (kind === 'analysis') return 'Разбор';
    return 'Главная тема';
  }

  function kindLabel(item) {
    if (!item) return '—';
    if (item.kind === 'speech') return capsuleKindLabel(item.capsuleKind || 'main');
    if (item.kind === 'jingle') return 'Джингл';
    return 'Музыка';
  }

  function kindClass(item) {
    if (!item) return 'kind-off';
    if (item.kind === 'speech') return 'kind-' + (item.capsuleKind || 'main');
    if (item.kind === 'jingle') return 'kind-jingle';
    return 'kind-music';
  }

  function slotText(block) {
    if (!block) return '—';
    if (block.launch) return 'Старт эфира';
    if (block.slot === 'digest') return 'Дайджест';
    if (block.slot === 'analysis') return 'Разбор';
    if (block.slot === 'main') return 'Главная тема';
    return 'Музыка';
  }

  function findItemIndex(items, offset) {
    if (!items || !items.length) return -1;
    for (var i = 0; i < items.length; i++) {
      var start = Number(items[i].startSec) || 0;
      var end = start + (Number(items[i].duration) || 0);
      if (offset >= start && offset < end) return i;
    }
    var last = items.length - 1;
    if (offset >= (Number(items[last].startSec) || 0)) return last;
    return 0;
  }

  function blockOffset(block, now) {
    var dur = Number(block.durationSec) || 0;
    return clamp(now - (Number(block.startsAt) || 0), 0, dur);
  }

  // ------------------------------------------------------------------ toast / banner / modal

  function toast(message, type) {
    toastEl.textContent = message;
    toastEl.className = 'toast' + (type === 'warn' ? ' is-warn' : type === 'error' ? ' is-error' : '');
    toastEl.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { toastEl.hidden = true; }, type === 'error' ? 8000 : 6000);
  }

  function showBanner(message, isError) {
    banner.textContent = message;
    banner.className = 'banner' + (isError ? ' is-error' : '');
    banner.hidden = false;
  }

  function hideBanner() { banner.hidden = true; }

  function confirmDialog(opts) {
    return new Promise(function (resolve) {
      modalResolve = resolve;
      modalTitle.textContent = opts.title || 'Подтвердите действие';
      modalText.textContent = opts.text || '';
      modalConfirm.textContent = opts.confirmLabel || 'Подтвердить';
      modalConfirm.className = 'btn ' + (opts.danger ? 'btn-danger' : 'btn-primary');
      modalCancel.textContent = opts.cancelLabel || 'Отмена';
      modalBackdrop.hidden = false;
      window.setTimeout(function () { modalConfirm.focus(); }, 20);
    });
  }

  function closeModal(result) {
    if (!modalResolve) return;
    var resolve = modalResolve;
    modalResolve = null;
    modalBackdrop.hidden = true;
    resolve(Boolean(result));
  }

  modalCancel.addEventListener('click', function () { closeModal(false); });
  modalConfirm.addEventListener('click', function () { closeModal(true); });
  modalBackdrop.addEventListener('click', function (ev) {
    if (ev.target === modalBackdrop) closeModal(false);
  });
  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Escape' && !modalBackdrop.hidden) closeModal(false);
  });

  // ------------------------------------------------------------------ API

  function api(path, opts) {
    opts = opts || {};
    var headers = { Accept: 'application/json' };
    if (token) headers.Authorization = 'Bearer ' + token;
    var init = { method: opts.method || 'GET', headers: headers, cache: 'no-store' };
    if (opts.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    return fetch(API_BASE + path, init).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!res.ok) {
          var err = new Error((data && data.message) || ('Ошибка сервера (' + res.status + ')'));
          err.status = res.status;
          err.code = data && data.error;
          throw err;
        }
        if (data === null || typeof data !== 'object') throw new Error('Сервер вернул некорректный ответ');
        return data;
      });
    });
  }

  function clearStoredToken() {
    try { window.localStorage.removeItem(TOKEN_KEY); } catch (e) {}
    try { window.sessionStorage.removeItem(TOKEN_KEY); } catch (e) {}
  }

  function storeToken(value, remember) {
    clearStoredToken();
    try {
      if (remember) window.localStorage.setItem(TOKEN_KEY, value);
      else window.sessionStorage.setItem(TOKEN_KEY, value);
    } catch (e) {}
  }

  function readStoredToken() {
    try {
      return window.localStorage.getItem(TOKEN_KEY) || window.sessionStorage.getItem(TOKEN_KEY) || '';
    } catch (e) {
      return '';
    }
  }

  function showLoginError(message) {
    loginError.textContent = message || '';
    loginError.hidden = !message;
  }

  function showLogin() {
    appView.hidden = true;
    loginView.hidden = false;
    state = null;
    stopLabPoll();
    setLabRunning(false);
    closeListeningPlayer();
    document.title = 'Вход — Точка Звучит';
    window.setTimeout(function () { try { loginToken.focus(); } catch (e) {} }, 30);
  }

  function showApp() {
    loginView.hidden = true;
    showLoginError('');
    appView.hidden = false;
    document.title = 'Пульт редакции — Точка Звучит';
  }

  function handleAuthError(message) {
    clearStoredToken();
    token = '';
    state = null;
    showLogin();
    showLoginError(message || 'Сессия истекла. Введите токен ещё раз.');
  }

  // ------------------------------------------------------------------ status & actions

  function setBusy(value) {
    busy = Boolean(value);
    [btnStart, btnStop, btnRebuild, btnEmergency, btnRefreshTop, btnSaveAnalysis].forEach(function (btn) {
      if (btn) btn.disabled = busy;
    });
  }

  function applyStatus(data) {
    state = data;
    var serverNow = Number(data.now);
    if (isFinite(serverNow)) skew = serverNow - Date.now() / 1000;
    lastStatusAt = Date.now();
    hideBanner();
    renderAll();
  }

  function loadStatus(opts) {
    opts = opts || {};
    if (pollPending || !token) return Promise.resolve();
    pollPending = true;
    if (!opts.silent) btnRefreshTop.disabled = true;
    return api('/api/admin/status')
      .then(function (data) {
        applyStatus(data);
      })
      .catch(function (err) {
        if (err && err.status === 401) {
          handleAuthError('Токен не подошёл или был изменён. Войдите снова.');
          return;
        }
        if (!opts.silent) showBanner('Не удалось обновить состояние: ' + (err && err.message ? err.message : 'сеть недоступна'), true);
      })
      .then(function () {
        pollPending = false;
        if (!busy) btnRefreshTop.disabled = false;
      });
  }

  function warningsFrom(res) {
    var warns = [];
    if (res && res.rebuild && res.rebuild.error) warns.push('расписание не пересобрано: ' + res.rebuild.error);
    var d = res && res.dispatch;
    if (d && !d.ok) {
      if (d.skipped && d.reason === 'disabled') return warns;
      if (d.skipped) warns.push(d.message || 'ручной запуск новостей не настроен');
      else warns.push('запуск новостей в GitHub: ' + (d.message || 'ошибка'));
    }
    return warns;
  }

  function runAction(work, onOk) {
    if (busy) return;
    setBusy(true);
    Promise.resolve()
      .then(work)
      .then(function (res) {
        var warns = warningsFrom(res);
        var message = onOk(res, warns);
        if (warns.length) toast((message ? message + ' ' : '') + 'Замечание: ' + warns.join('; '), 'warn');
        else if (message) toast(message, 'success');
        return loadStatus({ silent: true }).then(function () { reloadListening(); });
      })
      .catch(function (err) {
        if (err && err.status === 401) {
          handleAuthError('Токен не подошёл. Войдите снова.');
          return;
        }
        toast((err && err.message) || 'Не удалось выполнить действие', 'error');
      })
      .then(function () { setBusy(false); });
  }

  function onLoginSubmit(ev) {
    ev.preventDefault();
    var value = loginToken.value.trim();
    if (!value) {
      showLoginError('Введите токен администратора.');
      loginToken.focus();
      return;
    }
    showLoginError('');
    loginSubmit.disabled = true;
    loginSubmit.textContent = 'Проверяем…';
    token = value;
    api('/api/admin/status')
      .then(function (data) {
        storeToken(value, loginRemember.checked);
        loginToken.value = '';
        loginRemember.checked = false;
        applyStatus(data);
        showApp();
        loadArchive(true);
      })
      .catch(function (err) {
        token = '';
        if (err && err.status === 401) showLoginError('Неверный токен. Проверьте ADMIN_TOKEN и попробуйте снова.');
        else showLoginError('Не удалось связаться с пультом: ' + (err && err.message ? err.message : 'сеть недоступна'));
      })
      .then(function () {
        loginSubmit.disabled = false;
        loginSubmit.textContent = 'Войти в пульт';
      });
  }

  function onLogout() {
    confirmDialog({
      title: 'Выйти из пульта?',
      text: 'Токен будет удалён из этого браузера. Эфир продолжит работать без изменений.',
      confirmLabel: 'Выйти',
    }).then(function (ok) {
      if (!ok) return;
      clearStoredToken();
      token = '';
      state = null;
      showLogin();
    });
  }

  function reloadListening() {
    if (!token) return;
    if (listenView === 'upcoming') loadUpcoming();
    else loadArchive(true);
  }

  function onRefresh() {
    if (busy) return;
    loadStatus({ silent: false });
    reloadListening();
  }

  function onStart() {
    if (!state) return;
    var emergencyNow = state.settings.enabled && state.settings.mode === 'emergency';
    var body = emergencyNow ? { mode: 'live' } : {};
    runAction(function () {
      return api('/api/admin/start', { method: 'POST', body: body });
    }, function (res) {
      if (res.started) return 'Эфир запущен: звучит стартовый джингл, плееры подхватят его автоматически.';
      if (emergencyNow) return 'Аварийный режим выключен — эфир вернулся к новостям и музыке.';
      return 'Эфир уже идёт.';
    });
  }

  function onStop() {
    confirmDialog({
      title: 'Остановить эфир?',
      text: 'Публичные плееры покажут «Эфир скоро вернётся». Расписание, новости и музыка сохранятся — запустить эфир можно в любой момент.',
      confirmLabel: 'Остановить эфир',
      danger: true,
    }).then(function (ok) {
      if (!ok) return;
      runAction(function () {
        return api('/api/admin/stop', { method: 'POST', body: {} });
      }, function () {
        return 'Эфир остановлен.';
      });
    });
  }

  function onRebuild() {
    runAction(function () {
      return api('/api/admin/rebuild', { method: 'POST', body: {} });
    }, function (res) {
      var r = res.rebuild || {};
      var text = 'Сетка пересобрана: ' + (r.built != null ? r.built : '?') + ' отрезков';
      if (r.keptCurrent) text += ', текущий отрезок не тронут';
      return text + '.';
    });
  }

  function onSaveAnalysis() {
    if (busy) return;
    var body = { format: analysisFormat.value, frequency: analysisFrequency.value };
    runAction(function () {
      return api('/api/admin/analysis', { method: 'POST', body: body });
    }, function (res) {
      var a = res.analysis || {};
      var labels = {
        dialogue: 'диалог двух ведущих',
        monologue: 'монолог',
        hourly: '1 раз в час (:40)',
        twice: '2 раза в час (:20 и :50)',
        off: 'выключен',
      };
      var text = 'Настройки разбора сохранены: ' + (labels[a.format] || a.format) + ', ' + (labels[a.frequency] || a.frequency) + '.';
      var d = res.dispatch;
      if (d && d.ok) text += ' Запуск analysis.yml отправлен.';
      else if (d && d.skipped && a.frequency !== 'off') text += ' Ручной запуск из пульта не сработал (' + (d.reason || d.message || 'нет GITHUB_TOKEN') + '), но cron продолжит работу.';
      return text;
    });
  }

  function onEmergency() {
    if (!state) return;
    var live = state.settings.enabled;
    var emergencyNow = live && state.settings.mode === 'emergency';
    if (emergencyNow) {
      runAction(function () {
        return api('/api/admin/emergency', { method: 'POST', body: { enabled: false } });
      }, function () {
        return 'Аварийный режим выключен — эфир вернулся к новостям и музыке.';
      });
      return;
    }
    confirmDialog({
      title: live ? 'Включить аварийный режим?' : 'Запустить только музыку?',
      text: live
        ? 'Эфир перейдёт на музыку без новостных капсул. Плееры подхватят изменение в течение минуты, расписание сохранится.'
        : 'Эфир запустится сразу в аварийном режиме: только музыка, без новостей и стартового джингла.',
      confirmLabel: live ? 'Только музыка' : 'Запустить музыку',
    }).then(function (ok) {
      if (!ok) return;
      runAction(function () {
        return api('/api/admin/emergency', { method: 'POST', body: { enabled: true } });
      }, function (res) {
        if (res.started) return 'Эфир запущен в аварийном режиме: только музыка.';
        return 'Включён аварийный режим: в эфире только музыка.';
      });
    });
  }

  // ------------------------------------------------------------------ rendering

  function renderAll() {
    if (!state) return;
    var settings = state.settings || {};
    var live = Boolean(settings.enabled);
    var emergency = live && settings.mode === 'emergency';
    var liveState = state.state || {};
    var block = liveState.block || null;
    var config = state.config || {};
    var now = nowSec();

    // Top pill.
    topLivePill.className = 'live-pill' + (emergency ? ' is-emergency' : live ? ' is-live' : '');
    var launchActive = Boolean(block && block.launch);
    topLiveText.textContent = emergency ? 'Аварийный режим' : live ? (launchActive ? 'Старт эфира' : 'В эфире') : 'Не в эфире';
    updatedAtEl.textContent = 'Обновлено ' + fmtClock(now, true) + ' · Минск';

    // Control card.
    statusDot.className = 'status-dot' + (emergency ? ' is-emergency' : live ? ' is-live' : '');
    if (!live) {
      modeTitle.textContent = 'Эфир остановлен';
      modeSub.textContent = 'Публичный плеер показывает заглушку «Эфир скоро вернётся». Нажмите «Запустить эфир» — слушатели услышат стартовый джингл и подхватят прямой эфир.';
    } else if (emergency) {
      modeTitle.textContent = 'Только музыка';
      modeSub.textContent = 'Аварийный режим: новости отключены, звучит музыкальный нон-стоп. Вернуть полный эфир можно кнопкой «Вернуть полный эфир» или отключив аварийный режим.';
    } else if (launchActive) {
      modeTitle.textContent = 'Старт эфира';
      modeSub.textContent = 'Звучит стартовый блок: джингл и музыкальная подложка. Затем плееры перейдут на ближайший десятиминутный отрезок полной сетки.';
    } else {
      modeTitle.textContent = 'Эфир идёт';
      modeSub.textContent = 'Полный эфир: новости в начале каждого 10-минутного отрезка (:00/:30 — дайджест, остальные — главные темы), разбор по расписанию и лицензионная музыка. Начатый отрезок неизменен — свежие новости попадут в следующий.';
    }

    btnStart.hidden = live && !emergency;
    btnStart.textContent = emergency ? 'Вернуть полный эфир' : 'Запустить эфир';
    btnStop.hidden = !live;
    btnEmergency.textContent = emergency ? 'Выключить аварийный режим' : 'Аварийный режим';
    btnEmergency.className = 'btn btn-warn' + (emergency ? ' is-on' : '');
    setBusy(busy);

    // Facts.
    clear(factsList);
    var facts = [
      ['Режим', emergency ? 'Аварийный (только музыка)' : live ? (launchActive ? 'Полный эфир · старт' : 'Полный эфир') : 'Остановлен'],
      ['Запущен', settings.startedAt ? fmtDateTime(settings.startedAt) : '—'],
      ['Часть суток', live && block ? (block.daypartTitle || DAYPART_SHORT[block.daypart] || '—') : '—'],
      ['Текущий отрезок', live && block ? fmtClock(block.startsAt) + '–' + fmtClock(block.endsAt) + ' · ' + slotText(block) : '—'],
      ['Резерв', live && block ? (block.emergency ? 'Аварийный режим' : block.launch ? 'Стартовый блок' : block.fallback ? 'Музыкальная заглушка' : 'Не используется') : '—'],
      ['ID отрезка', live && block ? block.id : '—'],
    ];
    facts.forEach(function (pair) {
      var row = el('div', 'fact');
      row.appendChild(el('dt', '', pair[0]));
      row.appendChild(el('dd', '', pair[1]));
      factsList.appendChild(row);
    });

    if (config.githubConfigured) {
      configNote.className = 'config-note is-ok';
      configNote.textContent = 'GitHub Actions подключён (' + (config.repo || 'репозиторий') + '): запуск эфира и пересборка сетки вызывают news.yml.';
    } else {
      configNote.className = 'config-note';
      configNote.textContent = 'Ручной запуск новостей из пульта отключён: не заданы секрет GITHUB_TOKEN и/или переменная GITHUB_REPO. Эфир и расписание работают, а новости приходят по расписанию GitHub Actions.';
    }
    configNote.hidden = false;

    // Stats.
    var caps = (state.queues && state.queues.capsules) || {};
    statCapsulesValue.textContent = String(caps.total || 0);
    statCapsulesSub.textContent = 'Дайджестов: ' + (caps.digest || 0) + ' · Главных тем: ' + (caps.main || 0) + ' · Разборов: ' + (caps.analysis || 0);
    statCapsulesFoot.textContent = 'Увидено материалов в базе: ' + (caps.seenCount || 0);

    var manifest = state.manifest || {};
    statMusicValue.textContent = String(manifest.trackCount || 0);
    var mts = manifest.updatedAt ? Date.parse(manifest.updatedAt) : NaN;
    statMusicSub.textContent = 'Всего ' + (manifest.totalMin || 0) + ' мин' + (isFinite(mts) ? ' · обновлено ' + fmtDateTime(mts / 1000) : '');
    var by = manifest.byDaypart || {};
    var parts = DAYPART_ORDER.filter(function (k) { return by[k]; }).map(function (k) { return DAYPART_SHORT[k] + ' ' + by[k]; });
    statMusicFoot.textContent = parts.length ? 'Блоки: ' + parts.join(' · ') : 'Библиотека пуста — звучит резервный музыкальный луп';

    var futureCount = Number(state.queues && state.queues.futureCount) || 0;
    var lastEnd = state.queues && state.queues.lastSegmentEnd;
    statGridValue.textContent = String(futureCount);
    statGridValue.appendChild(el('small', '', 'отрезков'));
    statGridSub.textContent = lastEnd ? 'Горизонт до ' + fmtDateTime(lastEnd) : 'Будущие отрезки ещё не собраны';
    statGridFoot.textContent = lastEnd ? 'Запас вперёд: ' + fmtSpan(lastEnd - now) : 'Нажмите «Пересобрать сетку»';

    var ld = state.lastDispatch || null;
    if (!config.githubConfigured) {
      statDispatchValue.textContent = 'Выкл';
      statDispatchSub.textContent = config.repo ? 'Репозиторий: ' + config.repo : 'GITHUB_REPO не задана';
      statDispatchFoot.textContent = 'Нужны секрет GITHUB_TOKEN и переменная GITHUB_REPO в Worker';
    } else if (ld) {
      statDispatchValue.textContent = ld.ok ? 'OK' : ld.skipped ? 'Пропуск' : 'Сбой';
      statDispatchSub.textContent = 'Репозиторий: ' + (config.repo || '—');
      statDispatchFoot.textContent = fmtDateTime(ld.at) + ' · ' + ld.workflow + (ld.ok ? ' запущен' : (ld.message ? ' · ' + ld.message : ' не запущен'));
    } else {
      statDispatchValue.textContent = 'Готов';
      statDispatchSub.textContent = 'Репозиторий: ' + (config.repo || '—');
      statDispatchFoot.textContent = 'Ручных запусков из пульта ещё не было';
    }

    // Analysis settings.
    var analysis = settings.analysis || { format: 'dialogue', frequency: 'hourly', slots: [40] };
    if (document.activeElement !== analysisFormat) analysisFormat.value = analysis.format || 'dialogue';
    if (document.activeElement !== analysisFrequency) analysisFrequency.value = analysis.frequency || 'hourly';
    var formatLabel = analysis.format === 'monologue' ? 'монолог' : 'диалог';
    var freqLabel = analysis.frequency === 'off'
      ? 'выключен'
      : analysis.frequency === 'twice'
        ? '2 раза в час (:20 и :50)'
        : '1 раз в час (:40)';
    analysisMeta.textContent = 'Разборов в очереди: ' + (caps.analysis || 0) + ' · ' + formatLabel + ' · ' + freqLabel;
    analysisNote.textContent = analysis.frequency === 'off'
      ? 'Разбор выключен: в слотах звучат обычные главные темы. Включить можно в любой момент.'
      : 'Разборы готовятся с помощью ИИ по 2–4 свежим статьям портала; пометка об этом есть в плеере и на странице «Музыка и лицензии». Если разбора нет, в слоте звучит обычная главная тема.';

    // Now playing list.
    clear(blockItems);
    itemEls = [];
    lastNowItemIdx = -2;
    if (!liveState.live || !block || !Array.isArray(block.items) || !block.items.length) {
      blockItems.appendChild(el('li', 'empty', 'Сейчас ничего не воспроизводится.'));
      applyNowItem(-1);
    } else {
      block.items.forEach(function (item, idx) {
        var li = el('li', 'item');
        li.appendChild(el('span', 'item-time', fmtDur(item.startSec)));
        var body = el('div', 'item-body');
        body.appendChild(el('div', 'item-title', item.title || 'Без названия'));
        var subParts = [kindLabel(item), fmtDur(item.duration)];
        if (item.subtitle) subParts.push(item.subtitle);
        if (item.loop) subParts.push('луп');
        if (item.clipped) subParts.push('с затуханием');
        body.appendChild(el('div', 'item-sub', subParts.join(' · ')));
        li.appendChild(body);
        var right = el('div', 'item-right');
        right.appendChild(el('span', 'item-kind ' + kindClass(item)));
        var link = safeHttpUrl(item.link);
        if (link) {
          var a = el('a', 'item-link', '↗');
          a.href = link;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          a.setAttribute('aria-label', 'Открыть материал на сайте');
          a.title = 'Открыть материал на сайте';
          right.appendChild(a);
        }
        li.appendChild(right);
        blockItems.appendChild(li);
        itemEls.push(li);
      });
      applyNowItem(currentIndexForBlock(block));
    }

    renderUpcoming();
    renderEvents();
    updateNowProgress(true);
  }

  function currentIndexForBlock(block) {
    if (!block || !Array.isArray(block.items) || !block.items.length) return -1;
    return findItemIndex(block.items, blockOffset(block, nowSec()));
  }

  function applyNowItem(idx) {
    var liveState = (state && state.state) || {};
    var live = Boolean(state && state.settings && state.settings.enabled);
    var block = live ? liveState.block : null;
    var items = block && Array.isArray(block.items) ? block.items : [];
    lastNowItemIdx = idx;

    if (!block || idx < 0 || !items[idx]) {
      nowKind.className = 'chip kind-off';
      nowKind.textContent = live ? 'Ожидание' : 'Не в эфире';
      nowTitle.textContent = live ? 'Эфир собирается' : 'Эфир остановлен';
      nowSub.textContent = live
        ? 'Сервер ещё не отдал текущий отрезок. Обновите состояние через несколько секунд.'
        : ((liveState.message || 'Включите эфир, чтобы плееры начали вещание.'));
      return;
    }
    var item = items[idx];
    nowKind.className = 'chip ' + kindClass(item);
    nowKind.textContent = kindLabel(item);
    nowTitle.textContent = item.title || 'Без названия';
    var bits = [];
    if (item.subtitle) bits.push(item.subtitle);
    if (block.daypartTitle) bits.push(block.daypartTitle);
    bits.push(slotText(block));
    bits.push(fmtClock(block.startsAt) + '–' + fmtClock(block.endsAt));
    nowSub.textContent = bits.join(' · ');

    for (var i = 0; i < itemEls.length; i++) {
      if (i === idx) itemEls[i].classList.add('is-current');
      else itemEls[i].classList.remove('is-current');
      if (i < idx) itemEls[i].classList.add('is-past');
      else itemEls[i].classList.remove('is-past');
    }
  }

  function updateNowProgress(force) {
    if (!state) return;
    var now = nowSec();
    var live = state.settings && state.settings.enabled;
    var block = live ? state.state && state.state.block : null;
    if (!block || !block.items || !block.items.length || !state.state.live) {
      progressBar.style.width = '0%';
      progressLeft.textContent = '00:00 прошло';
      progressRight.textContent = '—';
      return;
    }
    var dur = Number(block.durationSec) || 1;
    var offset = clamp(now - (Number(block.startsAt) || 0), 0, dur);
    var pct = clamp((offset / dur) * 100, 0, 100);
    progressBar.style.width = pct.toFixed(2) + '%';
    progressLeft.textContent = fmtDur(offset) + ' прошло';
    progressRight.textContent = fmtDur(Math.max(0, dur - offset)) + ' осталось · до ' + fmtClock(block.endsAt);

    var idx = findItemIndex(block.items, offset);
    if (idx !== lastNowItemIdx) applyNowItem(idx);

    // If the segment has just ended, ask the Worker for the next one.
    if (now >= (Number(block.endsAt) || 0) + 0.4 && Date.now() - lastStatusAt > 4000 && !pollPending) {
      loadStatus({ silent: true });
    }
  }

  function renderUpcoming() {
    clear(upcomingBody);
    var list = (state.queues && state.queues.upcoming) || [];
    var future = Number(state.queues && state.queues.futureCount) || 0;
    var lastEnd = state.queues && state.queues.lastSegmentEnd;
    upcomingMeta.textContent = list.length
      ? 'Ближайшие ' + list.length + ' из ' + future + (lastEnd ? ' · горизонт до ' + fmtDateTime(lastEnd) : '')
      : '—';
    list.forEach(function (seg) {
      var tr = el('tr');
      tr.appendChild(el('td', 'nowrap', fmtClock(seg.startsAt) + '–' + fmtClock(seg.endsAt)));
      tr.appendChild(el('td', '', seg.daypartTitle || DAYPART_SHORT[seg.daypart] || '—'));
      tr.appendChild(el('td', '', seg.slotLabel || 'Музыка'));

      var speechTd = el('td', 'speech-cell');
      var speech = Array.isArray(seg.speech) ? seg.speech : [];
      if (speech.length) {
        speech.forEach(function (sp) {
          var line = el('div', 'speech-line');
          if (sp.id) {
            var play = el('button', 'play-btn play-btn-sm', '▶');
            play.type = 'button';
            play.title = 'Прослушать: ' + (sp.title || '');
            play.setAttribute('aria-label', 'Прослушать: ' + (sp.title || ''));
            play.addEventListener('click', function (ev) {
              ev.stopPropagation();
              playCapsule({ id: sp.id, title: sp.title, kind: sp.kind, audioUrl: '/api/audio/capsule/' + encodeURIComponent(sp.id) + '.m4a' });
            });
            line.appendChild(play);
          }
          var txt = el('span', '', capsuleKindLabel(sp.kind) + ' · ' + (sp.title || ''));
          line.appendChild(txt);
          speechTd.appendChild(line);
          speechTd.appendChild(el('small', '', fmtDur(sp.duration) + (sp.id ? ' · ' + sp.id : '')));
        });
      } else {
        speechTd.appendChild(el('span', 'muted', '—'));
      }
      tr.appendChild(speechTd);
      tr.appendChild(el('td', 'nowrap', String(seg.musicCount != null ? seg.musicCount : '—')));
      upcomingBody.appendChild(tr);
    });
    upcomingEmpty.hidden = list.length > 0;
  }

  // ------------------------------------------------------------------ listening room

  function audioUrl(path) {
    if (!path) return '';
    return API_BASE + path;
  }

  function syncPlayButtons() {
    var btns = document.querySelectorAll('.play-btn[data-play-id]');
    for (var i = 0; i < btns.length; i++) {
      var id = btns[i].getAttribute('data-play-id');
      var playing = activePlayId === id && !listenPlayer.hidden && !listenAudio.paused;
      btns[i].textContent = playing ? '❚❚' : '▶';
      btns[i].title = playing ? 'Пауза' : 'Прослушать';
    }
    var rows = document.querySelectorAll('.listen-item[data-capsule-id]');
    for (var j = 0; j < rows.length; j++) {
      var rid = rows[j].getAttribute('data-capsule-id');
      if (rid === activePlayId && !listenPlayer.hidden) rows[j].classList.add('is-playing');
      else rows[j].classList.remove('is-playing');
    }
  }

  function playCapsule(item) {
    if (!item || !item.id) return;
    var src = audioUrl(item.audioUrl || ('/api/audio/capsule/' + encodeURIComponent(item.id) + '.m4a'));
    if (activePlayId === item.id && !listenPlayer.hidden && listenAudio.getAttribute('src')) {
      if (listenAudio.paused) {
        var pr = listenAudio.play();
        if (pr && pr.catch) pr.catch(function () {});
      } else {
        listenAudio.pause();
      }
      return;
    }
    activePlayId = item.id;
    listenPlayerTitle.textContent = capsuleKindLabel(item.kind || 'main') + ' · ' + (item.title || item.id);
    listenPlayer.hidden = false;
    document.body.classList.add('has-listen-player');
    listenAudio.src = src;
    try { listenAudio.currentTime = 0; } catch (e) {}
    var p = listenAudio.play();
    if (p && p.catch) p.catch(function () {});
    syncPlayButtons();
  }

  function closeListeningPlayer() {
    try { listenAudio.pause(); } catch (e) {}
    listenAudio.removeAttribute('src');
    try { listenAudio.load(); } catch (e) {}
    activePlayId = null;
    listenPlayer.hidden = true;
    document.body.classList.remove('has-listen-player');
    syncPlayButtons();
  }

  function capsuleStatusText(item) {
    if (item.status === 'live') return 'сейчас в эфире';
    if (item.status === 'aired') return 'вышла в эфир';
    if (item.status === 'queued') return 'запланирована';
    if (item.status === 'waiting') return 'в запасе';
    return 'в архиве';
  }

  function buildCapsuleRow(item, opts) {
    opts = opts || {};
    var row = el('div', 'listen-item' + (activePlayId === item.id ? ' is-playing' : ''));
    row.setAttribute('data-capsule-id', item.id);

    var play = el('button', 'play-btn', '▶');
    play.type = 'button';
    play.setAttribute('data-play-id', item.id);
    play.setAttribute('aria-label', 'Прослушать: ' + (item.title || ''));
    play.title = 'Прослушать';
    play.addEventListener('click', function () { playCapsule(item); });
    row.appendChild(play);

    var body = el('div', 'listen-body');
    body.appendChild(el('div', 'capsule-title', item.title || 'Без названия'));
    var meta = el('div', 'capsule-meta');
    meta.appendChild(el('span', 'mini-chip' + (item.kind === 'main' ? ' main' : ''), capsuleKindLabel(item.kind)));
    if (item.rubric) meta.appendChild(el('span', '', item.rubric));
    if (opts.timeText) meta.appendChild(el('span', 'listen-when', opts.timeText));
    if (item.status) meta.appendChild(el('span', 'listen-status is-' + item.status, capsuleStatusText(item)));
    if (opts.queuePos) meta.appendChild(el('span', '', 'очередь №' + opts.queuePos));
    if (item.voice) meta.appendChild(el('span', 'listen-voice', 'голос: ' + item.voice));
    meta.appendChild(el('span', '', fmtDur(item.duration)));
    if (item.createdAt && !opts.hideCreated) meta.appendChild(el('span', '', 'создана ' + fmtDateTime(item.createdAt)));
    var srcs = Array.isArray(item.sources) ? item.sources : [];
    if (srcs.length) meta.appendChild(el('span', '', 'источников: ' + srcs.length));
    var link = safeHttpUrl(item.link);
    if (link) {
      var a = el('a', '', 'Материал ↗');
      a.href = link;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      meta.appendChild(a);
    }
    body.appendChild(meta);

    if (item.text) {
      var det = el('details', 'analysis-script listen-script');
      det.appendChild(el('summary', '', item.kind === 'analysis' ? 'Сценарий разбора и источники' : 'Текст и источники'));
      det.appendChild(el('pre', '', item.text));
      if (srcs.length) {
        var list = el('ul', 'analysis-sources');
        srcs.forEach(function (s) {
          var li = el('li');
          var sl = safeHttpUrl(s.link);
          if (sl) {
            var sa = el('a', '', s.title || sl);
            sa.href = sl;
            sa.target = '_blank';
            sa.rel = 'noopener noreferrer';
            li.appendChild(sa);
          } else {
            li.textContent = s.title || '';
          }
          list.appendChild(li);
        });
        det.appendChild(list);
      }
      body.appendChild(det);
    }
    row.appendChild(body);
    return row;
  }

  function handleListenError(err, targetList, message) {
    if (err && err.status === 401) {
      handleAuthError('Токен не подошёл. Войдите снова.');
      return;
    }
    var msg = (err && err.message) || 'сеть недоступна';
    if (targetList) {
      clear(targetList);
      targetList.appendChild(el('div', 'empty', message + ': ' + msg));
    }
    toast(message + ': ' + msg, 'error');
  }

  function archiveQuery(offset) {
    var q = 'view=archive&limit=' + ARCHIVE_PAGE + '&offset=' + offset;
    if (listenKind.value) q += '&kind=' + encodeURIComponent(listenKind.value);
    if (listenPeriod.value) q += '&period=' + encodeURIComponent(listenPeriod.value);
    var text = listenQuery.value.trim();
    if (text) q += '&q=' + encodeURIComponent(text);
    return q;
  }

  function loadArchive(reset) {
    if (!token) return;
    if (!reset && archiveLoading) return;
    archiveSeq += 1;
    var seq = archiveSeq;
    archiveLoading = true;
    if (reset) {
      archiveOffset = 0;
      archiveItems = [];
      archiveHasMore = false;
      btnArchiveMore.hidden = true;
      clear(archiveList);
      archiveList.appendChild(el('div', 'empty', 'Загружаем архив…'));
    }
    btnListenArchiveRefresh.disabled = true;
    api('/api/admin/capsules?' + archiveQuery(archiveOffset))
      .then(function (data) {
        if (seq !== archiveSeq) return;
        var items = Array.isArray(data.items) ? data.items : [];
        archiveTotal = Number(data.total) || 0;
        archiveHasMore = Boolean(data.hasMore);
        archiveItems = reset ? items : archiveItems.concat(items);
        archiveOffset = archiveItems.length;
        renderArchiveList();
        listenMeta.textContent = 'В архиве: ' + archiveTotal + ' капсул · обновлено ' + fmtClock(nowSec(), true);
      })
      .catch(function (err) {
        if (seq !== archiveSeq) return;
        handleListenError(err, archiveList, 'Не удалось загрузить архив');
      })
      .then(function () {
        if (seq !== archiveSeq) return;
        archiveLoading = false;
        btnListenArchiveRefresh.disabled = false;
      });
  }

  function renderArchiveList() {
    clear(archiveList);
    if (!archiveItems.length) {
      var filtered = Boolean(listenKind.value || listenQuery.value.trim() || (listenPeriod.value && listenPeriod.value !== 'all'));
      archiveList.appendChild(el('div', 'empty', filtered ? 'По выбранным фильтрам капсул нет.' : 'В архиве пока нет капсул.'));
      btnArchiveMore.hidden = true;
      return;
    }
    archiveItems.forEach(function (item) {
      var timeText = '';
      if (item.airedAt) {
        timeText = (item.status === 'live' ? 'в эфире с ' : 'в эфире ') + fmtDateTime(item.airedAt);
      } else if (item.futureAt) {
        timeText = 'выйдет ' + fmtDateTime(item.futureAt);
      }
      archiveList.appendChild(buildCapsuleRow(item, { timeText: timeText }));
    });
    btnArchiveMore.hidden = !archiveHasMore;
    btnArchiveMore.textContent = 'Показать ещё (' + Math.max(0, archiveTotal - archiveItems.length) + ')';
    syncPlayButtons();
  }

  function loadUpcoming() {
    if (!token) return;
    upcomingSeq += 1;
    var seq = upcomingSeq;
    upcomingListenMeta.textContent = 'Загружаем…';
    waitingMeta.textContent = '—';
    clear(upcomingScheduledList);
    clear(upcomingWaitingList);
    upcomingScheduledList.appendChild(el('div', 'empty', 'Загружаем расписание…'));
    api('/api/admin/capsules?view=upcoming')
      .then(function (data) {
        if (seq !== upcomingSeq) return;
        upcomingData = data;
        upcomingScheduledShown = UPCOMING_PAGE;
        renderUpcomingListening();
        listenUpcomingBadge.hidden = false;
        listenUpcomingBadge.textContent = String(data.queueTotal || 0);
        listenMeta.textContent = 'Впереди: ' + (data.scheduledTotal || 0) + ' слотов · в запасе: ' + (data.queueTotal || 0) + ' капсул';
      })
      .catch(function (err) {
        if (seq !== upcomingSeq) return;
        handleListenError(err, upcomingScheduledList, 'Не удалось загрузить будущий эфир');
        upcomingListenMeta.textContent = '—';
      });
  }

  function renderUpcomingListening() {
    var data = upcomingData || {};
    var scheduled = Array.isArray(data.scheduled) ? data.scheduled : [];
    var waiting = Array.isArray(data.waiting) ? data.waiting : [];
    clear(upcomingScheduledList);
    clear(upcomingWaitingList);

    if (!scheduled.length) {
      upcomingScheduledList.appendChild(el('div', 'empty', 'В расписании пока нет речевых слотов. Нажмите «Пересобрать сетку».'));
      upcomingListenMeta.textContent = '0 слотов';
      btnUpcomingMore.hidden = true;
    } else {
      upcomingScheduledShown = Math.min(Math.max(upcomingScheduledShown, UPCOMING_PAGE), scheduled.length);
      scheduled.slice(0, upcomingScheduledShown).forEach(function (item) {
        var timeText = fmtDateTime(item.startsAt) + '–' + fmtClock(item.endsAt) + (item.slotLabel ? ' · ' + item.slotLabel : '');
        upcomingScheduledList.appendChild(buildCapsuleRow(item, { timeText: timeText, hideCreated: true }));
      });
      upcomingListenMeta.textContent = 'Слотов: ' + scheduled.length + (data.horizonEnd ? ' · горизонт до ' + fmtDateTime(data.horizonEnd) : '');
      btnUpcomingMore.hidden = scheduled.length <= upcomingScheduledShown;
      btnUpcomingMore.textContent = 'Показать ещё слоты (' + Math.max(0, scheduled.length - upcomingScheduledShown) + ')';
    }

    if (!waiting.length) {
      upcomingWaitingList.appendChild(el('div', 'empty', 'Весь активный запас уже расставлен в ближайших слотах.'));
      waitingMeta.textContent = 'Очередь пуста';
    } else {
      waiting.forEach(function (item) {
        var timeText = item.estimatedAt ? '≈ ' + fmtDateTime(item.estimatedAt) : '≈ после ближайшего слота';
        upcomingWaitingList.appendChild(buildCapsuleRow(item, { timeText: timeText, queuePos: item.position, hideCreated: true }));
      });
      waitingMeta.textContent = 'Ожидают: ' + (data.queueTotal || waiting.length) + (data.nextSlotsFrom ? ' · оценка после ' + fmtDateTime(data.nextSlotsFrom) : '');
    }
    syncPlayButtons();
  }

  function setListenView(view) {
    listenView = view === 'upcoming' ? 'upcoming' : 'archive';
    var isArchive = listenView === 'archive';
    listenTabArchive.classList.toggle('is-active', isArchive);
    listenTabUpcoming.classList.toggle('is-active', !isArchive);
    listenTabArchive.setAttribute('aria-selected', isArchive ? 'true' : 'false');
    listenTabUpcoming.setAttribute('aria-selected', isArchive ? 'false' : 'true');
    listenArchivePane.hidden = !isArchive;
    listenUpcomingPane.hidden = isArchive;
    if (isArchive) loadArchive(true);
    else loadUpcoming();
  }

  // ------------------------------------------------------------------ voice lab

  function updateLabModeUI(forceSample) {
    var mode = labMode.value === 'dialogue' ? 'dialogue' : 'single';
    labVoiceBField.hidden = mode !== 'dialogue';
    labTextLabel.textContent = mode === 'dialogue' ? 'Текст пробы — по реплике на строку' : 'Текст пробы';
    labHint.textContent = LAB_HINTS[mode];
    var current = labText.value.trim();
    var previousSample = LAB_SAMPLES[labLastSampleMode] || '';
    if (forceSample || !current || current === previousSample) {
      if (labLastSampleMode !== mode || forceSample) labText.value = LAB_SAMPLES[mode];
    }
    labLastSampleMode = mode;
  }

  function stopLabPoll() {
    labPollToken += 1;
    if (labPollTimer) {
      window.clearTimeout(labPollTimer);
      labPollTimer = 0;
    }
  }

  function setLabRunning(running) {
    labRunning = Boolean(running);
    btnLabRun.disabled = labRunning;
    btnLabRun.textContent = labRunning ? 'Синтезирую…' : 'Озвучить пробу';
  }

  function pollLabPreview(id, pollToken, attempt) {
    if (pollToken !== labPollToken) return;
    api('/api/admin/voice-preview/' + encodeURIComponent(id))
      .then(function (data) {
        if (pollToken !== labPollToken) return;
        var st = data && data.status;
        if (st === 'done' && data.audioUrl) {
          setLabRunning(false);
          labStatus.textContent = 'Готово: ' + (data.voice || 'edge-tts');
          labStatus.className = 'lab-status is-ok';
          labAudio.src = audioUrl(data.audioUrl) + '?t=' + Date.now();
          labResult.hidden = false;
          labResultMeta.textContent = [data.voice || '', data.duration ? fmtDur(data.duration) : '', data.rate || '', data.pitch || '']
            .filter(Boolean)
            .join(' · ');
          try {
            var pr = labAudio.play();
            if (pr && pr.catch) pr.catch(function () {});
          } catch (e) {}
          return;
        }
        if (st === 'error') {
          setLabRunning(false);
          labStatus.textContent = 'Ошибка синтеза: ' + (data.message || 'неизвестная ошибка');
          labStatus.className = 'lab-status is-error';
          return;
        }
        if (attempt >= 64) {
          setLabRunning(false);
          labStatus.textContent = 'Проба не пришла за 2,5 минуты. Проверьте workflow «Voice preview» в GitHub Actions и попробуйте ещё раз.';
          labStatus.className = 'lab-status is-error';
          return;
        }
        labStatus.textContent = st === 'running'
          ? 'Синтезирую голос…'
          : 'В очереди на синтез… (' + Math.max(0, Math.round((attempt + 1) * 2.5)) + ' с)';
        labPollTimer = window.setTimeout(function () { pollLabPreview(id, pollToken, attempt + 1); }, 2500);
      })
      .catch(function (err) {
        if (pollToken !== labPollToken) return;
        if (err && err.status === 401) {
          handleAuthError('Токен не подошёл. Войдите снова.');
          setLabRunning(false);
          return;
        }
        if (err && err.status === 404 && attempt >= 8) {
          setLabRunning(false);
          labStatus.textContent = 'Проба не найдена или истекла. Попробуйте ещё раз.';
          labStatus.className = 'lab-status is-error';
          return;
        }
        if (attempt >= 64) {
          setLabRunning(false);
          labStatus.textContent = 'Нет связи с сервером: ' + ((err && err.message) || 'сеть недоступна');
          labStatus.className = 'lab-status is-error';
          return;
        }
        labPollTimer = window.setTimeout(function () { pollLabPreview(id, pollToken, attempt + 1); }, 2500);
      });
  }

  function runLabPreview() {
    if (labRunning) return;
    var mode = labMode.value === 'dialogue' ? 'dialogue' : 'single';
    var text = labText.value.trim();
    if (text.length < 5) {
      toast('Введите текст пробы (минимум 5 знаков)', 'warn');
      labText.focus();
      return;
    }
    if (mode === 'dialogue') {
      var lines = text.split(/\r?\n/).map(function (s) { return s.trim(); }).filter(Boolean);
      if (lines.length < 2) {
        toast('Для диалога нужно минимум две строки: реплика A и реплика B', 'warn');
        labText.focus();
        return;
      }
    }
    stopLabPoll();
    var pollToken = labPollToken;
    setLabRunning(true);
    labStatus.textContent = 'Отправляю пробу в GitHub Actions…';
    labStatus.className = 'lab-status';
    labResult.hidden = true;
    api('/api/admin/voice-preview', {
      method: 'POST',
      body: {
        mode: mode,
        text: text,
        voiceA: labVoiceA.value,
        voiceB: labVoiceB.value,
        rate: labRate.value,
        pitch: labPitch.value,
      },
    })
      .then(function (data) {
        if (pollToken !== labPollToken) return;
        labStatus.textContent = 'Проба запущена, обычно синтез занимает 20–60 секунд…';
        pollLabPreview(data.id, pollToken, 0);
      })
      .catch(function (err) {
        if (err && err.status === 401) {
          handleAuthError('Токен не подошёл. Войдите снова.');
          setLabRunning(false);
          return;
        }
        if (pollToken !== labPollToken) return;
        setLabRunning(false);
        labStatus.textContent = (err && err.message) || 'Не удалось запустить пробу';
        labStatus.className = 'lab-status is-error';
        toast(labStatus.textContent, 'error');
      });
  }

  function renderEvents() {
    clear(eventsList);
    var list = Array.isArray(state.events) ? state.events : [];
    eventsMeta.textContent = list.length ? 'Последние ' + list.length + ' событий' : '—';
    if (!list.length) {
      eventsList.appendChild(el('div', 'empty', 'Событий пока нет.'));
      return;
    }
    list.forEach(function (ev) {
      var row = el('div', 'event');
      row.title = 'Источник: ' + (ev.source || 'system');
      row.appendChild(el('span', 'event-time', fmtDateTime(ev.ts, true)));
      var lvl = ['info', 'warn', 'error'].indexOf(ev.level) >= 0 ? ev.level : 'info';
      row.appendChild(el('span', 'level ' + lvl, lvl === 'info' ? 'инфо' : lvl === 'warn' ? 'внимание' : 'ошибка'));
      row.appendChild(el('span', 'event-msg', ev.message || ''));
      eventsList.appendChild(row);
    });
  }

  // ------------------------------------------------------------------ timers & boot

  window.setInterval(function () {
    if (document.visibilityState !== 'visible' || appView.hidden || !state) return;
    updateNowProgress(false);
  }, 250);

  window.setInterval(function () {
    if (document.visibilityState !== 'visible' || appView.hidden || !token) return;
    loadStatus({ silent: true });
  }, 15000);

  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible' && token && !appView.hidden) loadStatus({ silent: true });
  });

  loginForm.addEventListener('submit', onLoginSubmit);
  btnLogout.addEventListener('click', onLogout);
  btnRefreshTop.addEventListener('click', onRefresh);
  btnStart.addEventListener('click', onStart);
  btnStop.addEventListener('click', onStop);
  btnRebuild.addEventListener('click', onRebuild);
  btnEmergency.addEventListener('click', onEmergency);
  btnSaveAnalysis.addEventListener('click', onSaveAnalysis);

  // Listening room events.
  listenTabArchive.addEventListener('click', function () { setListenView('archive'); });
  listenTabUpcoming.addEventListener('click', function () { setListenView('upcoming'); });
  btnListenArchiveRefresh.addEventListener('click', function () { loadArchive(true); });
  listenKind.addEventListener('change', function () { loadArchive(true); });
  listenPeriod.addEventListener('change', function () { loadArchive(true); });
  listenQuery.addEventListener('input', function () {
    if (listenQueryTimer) window.clearTimeout(listenQueryTimer);
    listenQueryTimer = window.setTimeout(function () {
      listenQueryTimer = 0;
      if (listenView === 'archive') loadArchive(true);
    }, 350);
  });
  btnArchiveMore.addEventListener('click', function () { loadArchive(false); });
  btnUpcomingMore.addEventListener('click', function () {
    upcomingScheduledShown += UPCOMING_PAGE;
    renderUpcomingListening();
  });
  btnListenClose.addEventListener('click', closeListeningPlayer);
  listenAudio.addEventListener('play', syncPlayButtons);
  listenAudio.addEventListener('pause', syncPlayButtons);
  listenAudio.addEventListener('ended', syncPlayButtons);
  listenAudio.addEventListener('error', function () {
    if (listenPlayer.hidden || !listenAudio.getAttribute('src')) return;
    toast('Не удалось воспроизвести аудио капсулы — возможно, файл ещё не загружен в KV.', 'error');
  });

  // Voice lab events.
  labMode.addEventListener('change', function () { updateLabModeUI(false); });
  btnLabRun.addEventListener('click', runLabPreview);
  labText.addEventListener('input', function () {
    if (labText.value.length > 600) labText.value = labText.value.slice(0, 600);
  });

  updateLabModeUI(true);
  token = readStoredToken();
  if (token) {
    showApp();
    loadStatus({ silent: false });
    loadArchive(true);
  } else {
    showLogin();
  }
})();
