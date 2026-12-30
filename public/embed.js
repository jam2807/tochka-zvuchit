/*!
 * Точка Звучит — embeddable live radio widget
 * Usage: <div data-tochka-zvuchit data-layout="compact"></div>
 *        <script src="https://tochka-zvuchit.jam85.workers.dev/embed.js" async></script>
 */
(function () {
  'use strict';

  var VERSION = '1.0.0';
  var SCRIPT_EL = document.currentScript;
  var SCRIPT_ORIGIN = '';
  try {
    if (SCRIPT_EL && SCRIPT_EL.src) SCRIPT_ORIGIN = new URL(SCRIPT_EL.src, location.href).origin;
  } catch (e) {
    SCRIPT_ORIGIN = '';
  }
  // Replaced by scripts/set_endpoints.mjs with the Cloudflare Worker origin.
  // Empty means: use the origin that serves embed.js (same-origin API).
  var DEFAULT_API_BASE = 'https://tochka-zvuchit.jam85.workers.dev';
  if (DEFAULT_API_BASE.indexOf('__TZ_') === 0) DEFAULT_API_BASE = '';
  var HOME_URL = 'https://tochka-zvuchit.jam85.workers.dev/';

  var WAVE_BARS = 28;
  var SILENT_WAV =
    'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAESsAABErAAABAAgAZGF0YQAAAAA=';
  var ICON_PLAY =
    '<svg viewBox="0 0 24 24" width="30" height="30" fill="currentColor" aria-hidden="true"><path d="M8.2 5.1v13.8a.7.7 0 0 0 1.08.6l10.1-6.9a.7.7 0 0 0 0-1.2L9.28 4.5a.7.7 0 0 0-1.08.6Z"/></svg>';
  var ICON_PAUSE =
    '<svg viewBox="0 0 24 24" width="30" height="30" fill="currentColor" aria-hidden="true"><rect x="6.5" y="4.5" width="4" height="15" rx="1.4"/><rect x="13.5" y="4.5" width="4" height="15" rx="1.4"/></svg>';

  var CSS = [
    ':host{display:block;contain:layout style;}',
    '.tz,.tz *{box-sizing:border-box;}',
    '.tz{',
    '  --tz-blue:#0033EF;--tz-blue-strong:#0028C8;--tz-lime:#C8FF3D;--tz-coral:#FF6B57;',
    '  --tz-bg:#ffffff;--tz-ink:#0A0D1A;--tz-muted:#5F677C;--tz-line:rgba(10,13,26,.10);',
    '  --tz-soft:rgba(0,51,239,.07);--tz-badge-bg:rgba(10,13,26,.055);--tz-title:#0A0D1A;',
    '  --tz-shadow:0 24px 60px -34px rgba(0,51,239,.55),0 2px 8px rgba(10,13,26,.05);',
    '  --tz-wave:linear-gradient(180deg,#0033EF 0%,#4D70FF 100%);',
    '  --tz-btn-bg:#0033EF;--tz-btn-ink:#ffffff;--tz-btn-shadow:0 14px 30px -12px rgba(0,51,239,.75);',
    '  position:relative;width:100%;isolation:isolate;overflow:hidden;',
    '  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,"Noto Sans",sans-serif;',
    '  font-size:14px;line-height:1.35;color:var(--tz-ink);background:var(--tz-bg);',
    '  border:1px solid var(--tz-line);border-radius:26px;padding:24px 26px 20px;box-shadow:var(--tz-shadow);',
    '  -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;',
    '}',
    '.tz[data-theme="dark"]{',
    '  --tz-bg:#0B1022;--tz-ink:#F5F7FF;--tz-muted:#9AA4C2;--tz-line:rgba(255,255,255,.11);',
    '  --tz-soft:rgba(120,150,255,.14);--tz-badge-bg:rgba(255,255,255,.08);--tz-title:#ffffff;',
    '  --tz-shadow:0 28px 70px -34px rgba(0,0,0,.85),0 0 0 1px rgba(255,255,255,.03);',
    '  --tz-wave:linear-gradient(180deg,#9BB2FF 0%,#C8FF3D 100%);',
    '  --tz-btn-bg:#2E54FF;--tz-btn-ink:#ffffff;--tz-btn-shadow:0 16px 32px -12px rgba(46,84,255,.8);',
    '}',
    '@media (prefers-color-scheme: dark){',
    '  .tz[data-theme="auto"]{',
    '    --tz-bg:#0B1022;--tz-ink:#F5F7FF;--tz-muted:#9AA4C2;--tz-line:rgba(255,255,255,.11);',
    '    --tz-soft:rgba(120,150,255,.14);--tz-badge-bg:rgba(255,255,255,.08);--tz-title:#ffffff;',
    '    --tz-shadow:0 28px 70px -34px rgba(0,0,0,.85),0 0 0 1px rgba(255,255,255,.03);',
    '    --tz-wave:linear-gradient(180deg,#9BB2FF 0%,#C8FF3D 100%);',
    '    --tz-btn-bg:#2E54FF;--tz-btn-ink:#ffffff;--tz-btn-shadow:0 16px 32px -12px rgba(46,84,255,.8);',
    '  }',
    '}',
    '.tz [hidden]{display:none !important;}',
    '.tz-glow{position:absolute;inset:0;z-index:-1;pointer-events:none;',
    '  background:radial-gradient(58% 70% at 100% 0%,rgba(0,51,239,.16) 0%,rgba(0,51,239,0) 70%),radial-gradient(40% 55% at 0% 100%,rgba(200,255,61,.16) 0%,rgba(200,255,61,0) 72%);}',
    '.tz[data-theme="dark"] .tz-glow{background:radial-gradient(58% 70% at 100% 0%,rgba(74,108,255,.30) 0%,rgba(74,108,255,0) 70%),radial-gradient(42% 60% at 0% 100%,rgba(200,255,61,.10) 0%,rgba(200,255,61,0) 72%);}',
    '@media (prefers-color-scheme: dark){.tz[data-theme="auto"] .tz-glow{background:radial-gradient(58% 70% at 100% 0%,rgba(74,108,255,.30) 0%,rgba(74,108,255,0) 70%),radial-gradient(42% 60% at 0% 100%,rgba(200,255,61,.10) 0%,rgba(200,255,61,0) 72%);}}',
    '.tz-head{display:flex;align-items:center;justify-content:space-between;gap:12px;}',
    '.tz-brand{display:flex;align-items:center;gap:10px;min-width:0;}',
    '.tz-logo{position:relative;flex:0 0 32px;width:32px;height:26px;display:block;}',
    '.tz-dot{position:absolute;border-radius:50%;display:block;will-change:transform;}',
    '.tz-dot--a{width:15px;height:15px;left:1px;top:3px;background:var(--tz-blue);}',
    '.tz-dot--b{width:11px;height:11px;right:2px;bottom:2px;background:var(--tz-lime);box-shadow:0 0 0 1px rgba(10,13,26,.12);}',
    '.tz[data-theme="dark"] .tz-dot--a{background:#6D8AFF;}',
    '.tz.is-playing .tz-dot--a{animation:tz-dot-a 1.4s ease-in-out infinite;}',
    '.tz.is-playing .tz-dot--b{animation:tz-dot-b 1.4s ease-in-out .22s infinite;}',
    '.tz-brandtext{display:flex;flex-direction:column;min-width:0;line-height:1.15;}',
    '.tz-brandtext strong{font-size:16px;font-weight:800;letter-spacing:-.025em;color:var(--tz-title);white-space:nowrap;}',
    '.tz-brandtext small{font-size:11.5px;font-weight:500;color:var(--tz-muted);margin-top:3px;white-space:nowrap;}',
    '.tz-badge{display:inline-flex;align-items:center;gap:6px;flex:0 0 auto;padding:6px 10px;border-radius:999px;background:var(--tz-badge-bg);font-size:11px;font-weight:700;letter-spacing:.02em;color:var(--tz-ink);white-space:nowrap;}',
    '.tz-badge i{width:7px;height:7px;border-radius:50%;background:var(--tz-muted);display:block;}',
    '.tz.is-playing .tz-badge i{background:var(--tz-coral);animation:tz-pulse 1.5s ease-in-out infinite;}',
    '.tz.is-loading .tz-badge i{background:var(--tz-blue);}',
    '.tz.is-paused .tz-badge i{background:#A2A9BC;}',
    '.tz.is-off .tz-badge i{background:#A2A9BC;}',
    '.tz.is-error .tz-badge i{background:var(--tz-coral);}',
    '.tz-main{display:flex;align-items:center;gap:18px;margin-top:20px;}',
    '.tz-info{flex:1 1 auto;min-width:0;}',
    '.tz-kicker{font-size:11px;font-weight:800;letter-spacing:.11em;text-transform:uppercase;color:var(--tz-blue);margin-bottom:7px;}',
    '.tz[data-theme="dark"] .tz-kicker{color:#9BB2FF;}',
    '@media (prefers-color-scheme: dark){.tz[data-theme="auto"] .tz-kicker{color:#9BB2FF;}}',
    '.tz-title{font-size:29px;line-height:1.1;font-weight:800;letter-spacing:-.035em;color:var(--tz-title);',
    '  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere;}',
    '.tz-sub{margin-top:8px;font-size:13.5px;line-height:1.42;color:var(--tz-muted);',
    '  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;}',
    '.tz-tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:12px;}',
    '.tz-tags span{display:inline-flex;align-items:center;padding:4px 9px;border-radius:999px;background:var(--tz-soft);color:var(--tz-blue);font-size:11px;font-weight:700;line-height:1.25;white-space:nowrap;max-width:100%;overflow:hidden;text-overflow:ellipsis;}',
    '.tz[data-theme="dark"] .tz-tags span{color:#B6C6FF;}',
    '@media (prefers-color-scheme: dark){.tz[data-theme="auto"] .tz-tags span{color:#B6C6FF;}}',
    '.tz-controls{flex:0 0 auto;display:flex;align-items:center;}',
    '.tz-play{position:relative;display:inline-flex;align-items:center;justify-content:center;width:74px;height:74px;padding:0;border:0;border-radius:50%;',
    '  background:var(--tz-btn-bg);color:var(--tz-btn-ink);cursor:pointer;box-shadow:var(--tz-btn-shadow);',
    '  transition:transform .18s ease,background .18s ease,box-shadow .18s ease;-webkit-tap-highlight-color:transparent;touch-action:manipulation;font:inherit;}',
    '.tz-play:hover{transform:scale(1.04);background:var(--tz-blue-strong);}',
    '.tz[data-theme="dark"] .tz-play:hover{background:#4267FF;}',
    '.tz-play:active{transform:scale(.97);}',
    '.tz-play:focus-visible{outline:3px solid var(--tz-lime);outline-offset:3px;}',
    '.tz-play-icon{display:inline-flex;align-items:center;justify-content:center;width:100%;height:100%;pointer-events:none;}',
    '.tz-play-icon svg{display:block;width:30px;height:30px;margin-left:2px;}',
    '.tz.is-playing .tz-play-icon svg{margin-left:0;}',
    '.tz-spinner{display:none;width:28px;height:28px;border-radius:50%;border:3px solid rgba(255,255,255,.32);border-top-color:#fff;animation:tz-spin .8s linear infinite;}',
    '.tz.is-loading .tz-play-icon{display:none;}',
    '.tz.is-loading .tz-spinner{display:block;}',
    '.tz.is-loading .tz-play{cursor:progress;}',
    '.tz-wave{display:flex;align-items:center;gap:3px;height:34px;margin-top:18px;overflow:hidden;}',
    '.tz-wave i{display:block;flex:1 1 0;min-width:2px;max-width:7px;height:100%;border-radius:99px;background:var(--tz-wave);opacity:.88;transform-origin:center center;transform:scaleY(.22);}',
    '.tz.is-playing .tz-wave i{animation:tz-bar 1.15s ease-in-out infinite alternate;animation-delay:calc(var(--i) * -.075s);}',
    '.tz.is-analysing .tz-wave i{animation:none;}',
    '.tz.is-paused .tz-wave i,.tz.is-off .tz-wave i,.tz.is-error .tz-wave i{opacity:.38;}',
    '.tz-foot{display:flex;align-items:center;justify-content:space-between;gap:10px 14px;flex-wrap:wrap;margin-top:16px;}',
    '.tz-meta{display:flex;align-items:center;gap:8px;min-width:0;font-size:11.5px;font-weight:600;color:var(--tz-muted);}',
    '.tz-meta-dot{width:3px;height:3px;border-radius:50%;background:currentColor;opacity:.6;flex:0 0 3px;}',
    '.tz-meta-item{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:190px;}',
    '.tz-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap;justify-content:flex-end;}',
    '.tz-link{font-size:12px;font-weight:700;color:var(--tz-blue);text-decoration:none;white-space:nowrap;border-radius:6px;}',
    '.tz-link:hover{text-decoration:underline;}',
    '.tz-link:focus-visible{outline:2px solid var(--tz-blue);outline-offset:3px;}',
    '.tz[data-theme="dark"] .tz-link{color:#B6C6FF;}',
    '@media (prefers-color-scheme: dark){.tz[data-theme="auto"] .tz-link{color:#B6C6FF;}}',
    '.tz-link--read{padding:5px 10px;border-radius:999px;background:var(--tz-soft);text-decoration:none;}',
    '.tz-link--read:hover{text-decoration:none;filter:brightness(.96);}',
    '.tz-volume{display:none;align-items:center;gap:7px;}',
    '.tz-volume input{width:74px;height:18px;accent-color:var(--tz-blue);cursor:pointer;margin:0;}',
    '.tz-bar{position:absolute;left:0;right:0;bottom:0;height:3px;background:transparent;overflow:hidden;}',
    '.tz-bar i{display:block;height:100%;width:0%;background:linear-gradient(90deg,var(--tz-blue),var(--tz-lime));border-radius:0 99px 99px 0;transition:width .25s linear;}',
    '.tz-sr{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0;}',
    /* compact */
    '.tz[data-layout="compact"]{padding:18px 18px 15px;border-radius:22px;}',
    '.tz[data-layout="compact"] .tz-brandtext small{display:none;}',
    '.tz[data-layout="compact"] .tz-main{margin-top:15px;gap:12px;}',
    '.tz[data-layout="compact"] .tz-title{font-size:21px;line-height:1.13;letter-spacing:-.03em;}',
    '.tz[data-layout="compact"] .tz-sub{font-size:12.5px;margin-top:6px;}',
    '.tz[data-layout="compact"] .tz-kicker{margin-bottom:5px;font-size:10px;}',
    '.tz[data-layout="compact"] .tz-play{width:58px;height:58px;}',
    '.tz[data-layout="compact"] .tz-play-icon svg{width:24px;height:24px;}',
    '.tz[data-layout="compact"] .tz-spinner{width:22px;height:22px;}',
    '.tz[data-layout="compact"] .tz-wave{height:26px;margin-top:14px;}',
    '.tz[data-layout="compact"] .tz-tags{display:none;}',
    '.tz[data-layout="compact"] .tz-foot{margin-top:13px;}',
    '.tz[data-layout="compact"] .tz-meta-item{max-width:150px;}',
    '.tz[data-layout="compact"] .tz-meta-item[data-state]{display:none;}',
    '.tz[data-layout="compact"] .tz-meta-dot{display:none;}',
    /* expanded */
    '.tz[data-layout="expanded"]{padding:28px 30px 22px;}',
    '.tz[data-layout="expanded"] .tz-title{font-size:32px;}',
    '.tz[data-layout="expanded"] .tz-wave{height:40px;margin-top:20px;}',
    '.tz[data-layout="expanded"] .tz-volume{display:inline-flex;}',
    /* bar */
    '.tz[data-layout="bar"]{display:flex;align-items:center;gap:14px;padding:10px 16px;border-radius:18px;min-height:66px;}',
    '.tz[data-layout="bar"] .tz-glow{display:none;}',
    '.tz[data-layout="bar"] .tz-head{margin:0;flex:0 0 auto;}',
    '.tz[data-layout="bar"] .tz-brand{gap:8px;}',
    '.tz[data-layout="bar"] .tz-logo{flex-basis:28px;width:28px;height:22px;}',
    '.tz[data-layout="bar"] .tz-dot--a{width:13px;height:13px;}',
    '.tz[data-layout="bar"] .tz-dot--b{width:10px;height:10px;}',
    '.tz[data-layout="bar"] .tz-brandtext strong{font-size:14px;}',
    '.tz[data-layout="bar"] .tz-brandtext small{display:none;}',
    '.tz[data-layout="bar"] .tz-badge{display:none;}',
    '.tz[data-layout="bar"] .tz-main{margin:0;flex:1 1 auto;gap:12px;min-width:0;}',
    '.tz[data-layout="bar"] .tz-kicker{font-size:9.5px;margin-bottom:2px;letter-spacing:.09em;}',
    '.tz[data-layout="bar"] .tz-title{font-size:15px;line-height:1.2;-webkit-line-clamp:1;letter-spacing:-.015em;font-weight:700;}',
    '.tz[data-layout="bar"] .tz-sub{display:none;}',
    '.tz[data-layout="bar"] .tz-tags{display:none;}',
    '.tz[data-layout="bar"] .tz-play{width:44px;height:44px;box-shadow:0 8px 18px -8px rgba(0,51,239,.7);}',
    '.tz[data-layout="bar"] .tz-play-icon svg{width:21px;height:21px;}',
    '.tz[data-layout="bar"] .tz-spinner{width:18px;height:18px;border-width:2px;}',
    '.tz[data-layout="bar"] .tz-wave,.tz[data-layout="bar"] .tz-foot{display:none;}',
    '.tz[data-layout="bar"] .tz-bar{height:2px;}',
    '@media (max-width:520px){',
    '  .tz[data-layout="expanded"]{padding:22px 20px 18px;border-radius:22px;}',
    '  .tz[data-layout="expanded"] .tz-title{font-size:26px;}',
    '  .tz[data-layout="expanded"] .tz-play{width:62px;height:62px;}',
    '  .tz[data-layout="expanded"] .tz-wave{height:32px;}',
    '  .tz[data-layout="bar"] .tz-brandtext{display:none;}',
    '}',
    '@keyframes tz-dot-a{0%,100%{transform:translateY(0);}50%{transform:translateY(-3px) scale(1.06);}}',
    '@keyframes tz-dot-b{0%,100%{transform:translateY(0);}50%{transform:translateY(3px) scale(1.06);}}',
    '@keyframes tz-pulse{0%,100%{opacity:1;transform:scale(1);}50%{opacity:.35;transform:scale(.72);}}',
    '@keyframes tz-spin{to{transform:rotate(360deg);}}',
    '@keyframes tz-bar{from{transform:scaleY(.16);}to{transform:scaleY(.92);}}',
    '@media (prefers-reduced-motion:reduce){',
    '  .tz *,.tz *::before,.tz *::after{animation:none !important;transition:none !important;}',
    '  .tz.is-playing .tz-wave i{transform:scaleY(.48);}',
    '  .tz.is-playing .tz-wave i:nth-child(3n){transform:scaleY(.78);}',
    '  .tz.is-playing .tz-wave i:nth-child(3n+1){transform:scaleY(.3);}',
    '}',
  ].join('\n');

  var HTML = [
    '<section class="tz" part="root" data-layout="compact" data-theme="light" aria-label="Точка Звучит — онлайн-радио">',
    '  <div class="tz-glow" aria-hidden="true"></div>',
    '  <header class="tz-head">',
    '    <div class="tz-brand">',
    '      <span class="tz-logo" aria-hidden="true"><i class="tz-dot tz-dot--a"></i><i class="tz-dot tz-dot--b"></i></span>',
    '      <span class="tz-brandtext"><strong>Точка Звучит</strong><small>Портал, который звучит</small></span>',
    '    </div>',
    '    <span class="tz-badge" data-badge><i></i><span data-badge-text>Эфир 24/7</span></span>',
    '  </header>',
    '  <div class="tz-main">',
    '    <div class="tz-info">',
    '      <div class="tz-kicker" data-kicker>Прямой эфир</div>',
    '      <div class="tz-title" data-title aria-live="polite">Включите эфир</div>',
    '      <div class="tz-sub" data-subtitle>Новости Точки.by, разборы и лицензионная музыка</div>',
    '      <div class="tz-tags" data-tags hidden><span data-tag-slot></span><span data-tag-daypart></span></div>',
    '    </div>',
    '    <div class="tz-controls">',
    '      <button class="tz-play" data-play type="button" aria-label="Включить эфир">',
    '        <span class="tz-play-icon" data-play-icon aria-hidden="true"></span>',
    '        <span class="tz-spinner" aria-hidden="true"></span>',
    '      </button>',
    '    </div>',
    '  </div>',
    '  <div class="tz-wave" data-wave aria-hidden="true"></div>',
    '  <footer class="tz-foot">',
    '    <div class="tz-meta">',
    '      <span class="tz-meta-item" data-daypart>Точка Звучит</span>',
    '      <span class="tz-meta-dot" aria-hidden="true"></span>',
    '      <span class="tz-meta-item" data-state>Нажмите Play, чтобы слушать</span>',
    '    </div>',
    '    <div class="tz-actions">',
    '      <label class="tz-volume" title="Громкость"><span class="tz-sr">Громкость</span><input data-volume type="range" min="0" max="100" value="85" aria-label="Громкость"></label>',
    '      <a class="tz-link tz-link--read" data-read hidden target="_blank" rel="noopener noreferrer">Читать на tochka.by</a>',
    '      <a class="tz-link tz-link--home" data-home target="_blank" rel="noopener noreferrer">Открыть плеер</a>',
    '    </div>',
    '  </footer>',
    '  <div class="tz-bar" aria-hidden="true"><i data-progress></i></div>',
    '</section>',
  ].join('\n');

  function normalizeLayout(value) {
    return value === 'expanded' || value === 'bar' ? value : 'compact';
  }

  function normalizeTheme(value) {
    return value === 'dark' || value === 'auto' ? value : 'light';
  }

  function resolveApiBase(container) {
    var attr = container.getAttribute('data-api');
    if (attr) return attr.replace(/\/+$/, '');
    if (SCRIPT_EL) {
      var scriptAttr = SCRIPT_EL.getAttribute('data-api');
      if (scriptAttr) return scriptAttr.replace(/\/+$/, '');
    }
    if (window.TZ_API_BASE) return String(window.TZ_API_BASE).replace(/\/+$/, '');
    if (DEFAULT_API_BASE) return DEFAULT_API_BASE.replace(/\/+$/, '');
    return SCRIPT_ORIGIN;
  }

  function resolveUrl(base, url) {
    if (typeof url !== 'string' || !url) return '';
    if (/^https?:\/\//i.test(url)) return url;
    if (url.charAt(0) === '/' && base) return base + url;
    return url;
  }

  function safeLink(url) {
    if (typeof url !== 'string') return '';
    return /^https?:\/\//i.test(url) ? url : '';
  }

  function findItemIndex(items, offset) {
    if (!items || !items.length) return -1;
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      var start = Number(it.startSec) || 0;
      var end = start + (Number(it.duration) || 0);
      if (offset >= start && offset < end) return i;
    }
    // Slight floating point overrun at the very end: stay on the last item.
    var last = items.length - 1;
    if (offset >= (Number(items[last].startSec) || 0)) return last;
    return 0;
  }

  function formatMinskTime(epochSec) {
    var d = new Date((Math.floor(epochSec) + 3 * 3600) * 1000);
    var h = d.getUTCHours();
    var m = d.getUTCMinutes();
    return (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m;
  }

  function createPlayer(container) {
    var shadow;
    try {
      if (container.shadowRoot) return null;
      shadow = container.attachShadow({ mode: 'open' });
    } catch (e) {
      return null;
    }
    shadow.innerHTML = '<style>' + CSS + '</style>' + HTML;

    var $ = function (sel) { return shadow.querySelector(sel); };
    var rootEl = $('.tz');
    var layout = normalizeLayout(container.getAttribute('data-layout'));
    var theme = normalizeTheme(container.getAttribute('data-theme'));
    var apiBase = resolveApiBase(container);
    var homeUrl = container.getAttribute('data-home') || HOME_URL;
    rootEl.setAttribute('data-layout', layout);
    rootEl.setAttribute('data-theme', theme);

    var elBadgeText = $('[data-badge-text]');
    var elKicker = $('[data-kicker]');
    var elTitle = $('[data-title]');
    var elSubtitle = $('[data-subtitle]');
    var elTags = $('[data-tags]');
    var elTagSlot = $('[data-tag-slot]');
    var elTagDaypart = $('[data-tag-daypart]');
    var elPlay = $('[data-play]');
    var elPlayIcon = $('[data-play-icon]');
    var elWave = $('[data-wave]');
    var elDaypart = $('[data-daypart]');
    var elState = $('[data-state]');
    var elRead = $('[data-read]');
    var elHome = $('[data-home]');
    var elVolume = $('[data-volume]');
    var elProgress = $('[data-progress]');

    elHome.setAttribute('href', homeUrl);

    var bars = [];
    for (var bi = 0; bi < WAVE_BARS; bi++) {
      var bar = document.createElement('i');
      bar.style.setProperty('--i', String(bi));
      var base = 0.2 + 0.55 * Math.abs(Math.sin(bi * 0.73 + 0.4)) * (0.6 + 0.4 * Math.abs(Math.cos(bi * 0.31)));
      bar.style.transform = 'scaleY(' + Math.max(0.16, Math.min(0.86, base)).toFixed(3) + ')';
      elWave.appendChild(bar);
      bars.push(bar);
    }

    var audio = new Audio();
    audio.preload = 'auto';
    audio.setAttribute('playsinline', '');
    audio.setAttribute('webkit-playsinline', '');

    var state = {
      phase: 'idle',
      live: false,
      mode: 'off',
      block: null,
      item: null,
      itemIndex: -1,
      clockSkew: 0,
      connectedOnce: false,
      engaged: false,
      waiting: false,
      unlocked: false,
      connecting: false,
      fetchingBlock: false,
      blockRetry: 0,
      itemRetry: 0,
      volume: 0.85,
      audioCtx: null,
      gainNode: null,
      analyser: null,
      analyserData: null,
      graphTried: false,
      rafId: 0,
      currentSrc: '',
      pendingSeek: null,
      seekingLock: false,
      seekingLockTimer: 0,
      fadeDone: false,
      preloadEl: null,
      preloadSrc: '',
      pollTimer: 0,
      waitTimer: 0,
      lastMinuteShown: '',
      lastFailedKey: '',
      ready: false,
    };

    // Cached UI values to avoid touching the DOM on every tick.
    var ui = {
      phase: '', badge: '', kicker: '', title: '', subtitle: '',
      tagSlot: '', tagDaypart: '', tagsHidden: true, daypart: '', state: '',
      playLabel: '', icon: '', readHidden: true, readHref: '',
    };

    function serverNow() {
      return Date.now() / 1000 + state.clockSkew;
    }

    function setText(el, key, value) {
      if (ui[key] !== value) {
        ui[key] = value;
        el.textContent = value;
      }
    }

    function currentBlockTitle() {
      return state.block ? state.block.daypartTitle || '' : '';
    }

    function slotNameFor(item) {
      if (!item) return '';
      if (item.kind === 'speech') {
        if (item.capsuleKind === 'digest') return 'Дайджест';
        if (item.capsuleKind === 'analysis') return 'Разбор';
        return 'Главная тема';
      }
      if (item.kind === 'jingle') return 'Старт эфира';
      return 'Музыка';
    }

    function setPhase(phase) {
      state.phase = phase;
      render();
      if (phase !== 'playing') {
        stopAnalyserLoop();
      } else {
        startAnalyserLoop();
      }
    }

    function render() {
      var phase = state.phase;
      rootEl.classList.remove('is-idle', 'is-loading', 'is-playing', 'is-paused', 'is-off', 'is-error');
      rootEl.classList.add('is-' + phase);

      var badge = '';
      var kicker = '';
      var title = '';
      var subtitle = '';
      var daypartText = 'Точка Звучит';
      var stateText = '';
      var playLabel = 'Включить эфир';
      var slotTag = '';
      var daypartTag = '';
      var tagsHidden = true;
      var readUrl = '';

      var item = state.item;
      var block = state.block;

      if (phase === 'playing' && item && block) {
        badge = 'В эфире';
        if (item.kind === 'speech') {
          if (item.capsuleKind === 'analysis') {
            kicker = 'Разбор • по материалам Точки.бай';
            subtitle = item.subtitle || 'Подготовлен с помощью ИИ';
          } else {
            kicker = 'Новости • ' + (item.capsuleKind === 'digest' ? 'Дайджест' : 'Главная тема');
            subtitle = item.subtitle || 'Точка.by';
          }
          title = item.title || 'Новости Точки';
          readUrl = safeLink(item.link);
        } else if (item.kind === 'jingle') {
          kicker = 'Эфир начинается';
          title = item.title || 'Точка Звучит';
          subtitle = item.subtitle || 'Портал, который звучит';
        } else {
          kicker = 'Сейчас в эфире';
          title = item.title || 'Точка Звучит';
          subtitle = item.subtitle || 'Лицензионная музыка';
        }
        slotTag = slotNameFor(item);
        daypartTag = block.emergency || block.fallback
          ? 'Музыкальный нон-стоп'
          : block.daypartTitle || block.daypartShort || 'Точка Звучит';
        tagsHidden = false;
        daypartText = block.emergency || block.fallback ? 'Нон-стоп' : block.daypartShort || 'Точка Звучит';
        stateText = 'Минск, ' + formatMinskTime(serverNow());
        playLabel = 'Пауза';
      } else if (phase === 'loading') {
        badge = 'Подключаемся';
        kicker = 'Прямой эфир';
        title = 'Настраиваем волну…';
        subtitle = 'Секунда — и вы в прямом эфире';
        stateText = 'Подключение';
        playLabel = 'Подключаемся';
      } else if (phase === 'paused') {
        badge = 'Пауза';
        kicker = 'Пауза';
        title = 'Вы отстали от эфира';
        subtitle = 'Нажмите Play — вернём вас в прямой эфир';
        daypartText = currentBlockTitle() || 'Точка Звучит';
        stateText = 'Пауза';
        playLabel = 'Вернуться в эфир';
      } else if (phase === 'off') {
        badge = 'Не в эфире';
        kicker = 'Точка Звучит';
        title = 'Эфир скоро вернётся';
        subtitle = state.waiting
          ? 'Эфир скоро начнётся. Включим автоматически, как только выйдем в эфир.'
          : 'Мы уже готовим следующую программу. Загляните чуть позже.';
        stateText = 'Не в эфире';
        playLabel = 'Проверить эфир';
      } else if (phase === 'error') {
        badge = 'Нет связи';
        kicker = 'Нет связи';
        title = 'Не удалось поймать волну';
        subtitle = 'Проверьте интернет и попробуйте ещё раз.';
        stateText = 'Ошибка сети';
        playLabel = 'Попробовать снова';
      } else {
        // idle
        badge = state.live ? 'В эфире' : 'Эфир 24/7';
        kicker = 'Прямой эфир';
        title = state.live ? 'Эфир уже идёт' : 'Включите «Точку Звучит»';
        subtitle = state.live
          ? 'Новости каждые 10 минут, разборы и лицензионная музыка. Нажмите Play, чтобы слушать.'
          : 'Новости Точки.by, разборы и лицензионная музыка. 24/7, бесплатно.';
        daypartText = currentBlockTitle() || 'Точка Звучит';
        stateText = 'Нажмите Play, чтобы слушать';
        playLabel = 'Включить эфир';
      }

      setText(elBadgeText, 'badge', badge);
      setText(elKicker, 'kicker', kicker);
      setText(elTitle, 'title', title);
      setText(elSubtitle, 'subtitle', subtitle);
      setText(elTagSlot, 'tagSlot', slotTag);
      setText(elTagDaypart, 'tagDaypart', daypartTag);
      setText(elDaypart, 'daypart', daypartText);

      var clockText = stateText;
      if (phase === 'playing' && block) {
        var mm = formatMinskTime(serverNow());
        if (mm !== state.lastMinuteShown) {
          state.lastMinuteShown = mm;
          clockText = 'Минск, ' + mm;
        } else {
          clockText = ui.state.indexOf('Минск, ') === 0 ? ui.state : 'Минск, ' + mm;
        }
      }
      setText(elState, 'state', clockText);

      if (ui.tagsHidden !== tagsHidden) {
        ui.tagsHidden = tagsHidden;
        if (tagsHidden) elTags.setAttribute('hidden', '');
        else elTags.removeAttribute('hidden');
      }

      if (ui.readHidden !== !readUrl) {
        ui.readHidden = !readUrl;
        if (readUrl) {
          elRead.setAttribute('href', readUrl);
          elRead.removeAttribute('hidden');
        } else {
          elRead.setAttribute('hidden', '');
          elRead.removeAttribute('href');
        }
      } else if (readUrl && elRead.getAttribute('href') !== readUrl) {
        elRead.setAttribute('href', readUrl);
      }

      if (ui.playLabel !== playLabel) {
        ui.playLabel = playLabel;
        elPlay.setAttribute('aria-label', playLabel);
      }

      var iconKind = phase === 'playing' ? 'pause' : 'play';
      if (ui.icon !== iconKind) {
        ui.icon = iconKind;
        elPlayIcon.innerHTML = iconKind === 'pause' ? ICON_PAUSE : ICON_PLAY;
      }

      updateProgressFromState();
    }

    function updateProgressFromState() {
      if (!state.block || state.phase === 'idle' || state.phase === 'off' || state.phase === 'error') {
        elProgress.style.width = state.phase === 'paused' ? elProgress.style.width : '0%';
        return;
      }
      var now = serverNow();
      var dur = Number(state.block.durationSec) || 1;
      var pct = Math.max(0, Math.min(100, ((now - state.block.startsAt) / dur) * 100));
      elProgress.style.width = pct.toFixed(2) + '%';
    }

    function updateProgress(offset, block) {
      var dur = Number(block.durationSec) || 1;
      var pct = Math.max(0, Math.min(100, (offset / dur) * 100));
      elProgress.style.width = pct.toFixed(2) + '%';
      if (state.phase === 'playing') {
        var mm = formatMinskTime(serverNow());
        if (mm !== state.lastMinuteShown) {
          state.lastMinuteShown = mm;
          setText(elState, 'state', 'Минск, ' + mm);
        }
      }
    }

    // ------------------------------------------------------------------ Web Audio
    function ensureGraph() {
      if (state.graphTried) return;
      state.graphTried = true;
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) {
        audio.volume = state.volume;
        return;
      }
      try {
        var ctx = new AC();
        var source = ctx.createMediaElementSource(audio);
        var gain = ctx.createGain();
        gain.gain.value = state.volume;
        var analyser = ctx.createAnalyser();
        analyser.fftSize = 128;
        analyser.smoothingTimeConstant = 0.8;
        source.connect(gain);
        gain.connect(analyser);
        analyser.connect(ctx.destination);
        state.audioCtx = ctx;
        state.gainNode = gain;
        state.analyser = analyser;
        state.analyserData = new Uint8Array(analyser.frequencyBinCount);
      } catch (e) {
        state.audioCtx = null;
        state.gainNode = null;
        state.analyser = null;
        state.analyserData = null;
        audio.volume = state.volume;
      }
    }

    function resumeContext() {
      if (state.audioCtx && state.audioCtx.state === 'suspended') {
        try {
          var p = state.audioCtx.resume();
          if (p && p.catch) p.catch(function () {});
        } catch (e) {}
      }
    }

    function unlockAudio() {
      resumeContext();
      if (state.unlocked) return;
      state.unlocked = true;
      try {
        // A silent play() inside the user gesture unlocks iOS Safari's audio element.
        audio.removeAttribute('crossorigin');
        audio.src = SILENT_WAV;
        var p = audio.play();
        if (p && p.catch) p.catch(function () {});
      } catch (e) {}
    }

    function resetGain() {
      state.fadeDone = false;
      if (state.gainNode && state.audioCtx) {
        try {
          state.gainNode.gain.cancelScheduledValues(state.audioCtx.currentTime);
          state.gainNode.gain.setValueAtTime(state.volume, state.audioCtx.currentTime);
        } catch (e) {}
      } else {
        audio.volume = state.volume;
      }
    }

    function rampGain(target, seconds) {
      if (!state.gainNode || !state.audioCtx) return;
      try {
        var now = state.audioCtx.currentTime;
        var g = state.gainNode.gain;
        g.cancelScheduledValues(now);
        g.setValueAtTime(Math.max(0.0001, g.value), now);
        g.linearRampToValueAtTime(Math.max(0.0001, target), now + Math.max(0.05, seconds));
      } catch (e) {}
    }

    function startAnalyserLoop() {
      if (!state.analyser || state.rafId) return;
      rootEl.classList.add('is-analysing');
      var data = state.analyserData;
      var frame = function () {
        if (state.phase !== 'playing' || !state.analyser) {
          state.rafId = 0;
          return;
        }
        try {
          state.analyser.getByteFrequencyData(data);
        } catch (e) {
          state.rafId = 0;
          rootEl.classList.remove('is-analysing');
          return;
        }
        for (var i = 0; i < bars.length; i++) {
          var bin = Math.min(data.length - 1, 1 + Math.floor((i * data.length * 0.58) / bars.length));
          var v = data[bin] / 255;
          var h = Math.max(0.12, Math.min(1, 0.12 + Math.pow(v, 1.25) * 1.08));
          bars[i].style.transform = 'scaleY(' + h.toFixed(3) + ')';
        }
        state.rafId = window.requestAnimationFrame(frame);
      };
      state.rafId = window.requestAnimationFrame(frame);
    }

    function stopAnalyserLoop() {
      if (state.rafId) {
        window.cancelAnimationFrame(state.rafId);
        state.rafId = 0;
      }
      rootEl.classList.remove('is-analysing');
      for (var i = 0; i < bars.length; i++) {
        var base = 0.2 + 0.55 * Math.abs(Math.sin(i * 0.73 + 0.4)) * (0.6 + 0.4 * Math.abs(Math.cos(i * 0.31)));
        bars[i].style.transform = 'scaleY(' + Math.max(0.16, Math.min(0.86, base)).toFixed(3) + ')';
      }
    }

    // ------------------------------------------------------------------ Network
    function fetchNow() {
      var url = apiBase + '/api/now?t=' + Date.now();
      var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
      var timer = 0;
      if (ctrl) timer = window.setTimeout(function () { ctrl.abort(); }, 9000);
      return fetch(url, {
        method: 'GET',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
        signal: ctrl ? ctrl.signal : undefined,
      })
        .then(function (res) {
          if (!res.ok) throw new Error('http_' + res.status);
          return res.json();
        })
        .then(function (data) {
          if (!data || typeof data !== 'object') throw new Error('bad_json');
          if (typeof data.now === 'number') state.clockSkew = data.now - Date.now() / 1000;
          return data;
        })
        .finally(function () {
          if (timer) window.clearTimeout(timer);
        });
    }

    function applyServerData(data) {
      if (data.live && data.block && Array.isArray(data.block.items) && data.block.items.length) {
        state.live = true;
        state.mode = data.mode || 'live';
        state.block = data.block;
      } else {
        state.live = false;
        state.mode = 'off';
        state.block = null;
        state.item = null;
        state.itemIndex = -1;
      }
    }

    function stopAudio() {
      try {
        audio.pause();
      } catch (e) {}
      try {
        audio.removeAttribute('src');
        audio.load();
      } catch (e) {}
      state.currentSrc = '';
      state.item = null;
      state.itemIndex = -1;
      state.pendingSeek = null;
      if (state.preloadEl) {
        try { state.preloadEl.removeAttribute('src'); state.preloadEl.load(); } catch (e) {}
        state.preloadEl = null;
        state.preloadSrc = '';
      }
      stopAnalyserLoop();
    }

    function setPreload(nextItem) {
      if (!nextItem) return;
      var nextSrc = resolveUrl(apiBase, nextItem.url);
      if (!nextSrc || state.preloadSrc === nextSrc) return;
      try {
        var a = new Audio();
        a.preload = 'auto';
        a.crossOrigin = 'anonymous';
        a.src = nextSrc;
        state.preloadEl = a;
        state.preloadSrc = nextSrc;
      } catch (e) {}
    }

    function playItem(index, offset, force) {
      var items = state.block && state.block.items;
      if (!items || !items[index]) return;
      var item = items[index];
      var local = offset - (Number(item.startSec) || 0);
      if (local < 0) local = 0;
      var fileDur = Number(item.fileDuration) || Number(item.duration) || 1;
      var target = item.loop ? (local % fileDur) : Math.min(local, Math.max(0, (Number(item.duration) || 1) - 0.03));
      if (target < 0.02) target = 0;

      var changed = state.item !== item || state.itemIndex !== index || force;
      state.item = item;
      state.itemIndex = index;
      resetGain();

      var src = resolveUrl(apiBase, item.url);
      if (!src) return;

      if (changed || state.currentSrc !== src) {
        state.currentSrc = src;
        state.pendingSeek = target;
        audio.crossOrigin = 'anonymous';
        audio.loop = Boolean(item.loop);
        audio.src = src;
        try { audio.load(); } catch (e) {}
        if (audio.readyState >= 1) {
          applyPendingSeek();
        }
      } else if (Math.abs(audio.currentTime - target) > 1.5) {
        try { audio.currentTime = target; } catch (e) {}
      }

      setPreload(items[index + 1]);
      state.connectedOnce = true;
      setPhase('playing');
      resumeContext();
      var p;
      try {
        p = audio.play();
      } catch (e) {
        handleAudioFailure();
        return;
      }
      if (p && p.catch) {
        p.catch(function (err) {
          if (err && err.name === 'AbortError') return;
          if (err && err.name === 'NotAllowedError') {
            state.waiting = false;
            stopWaitPolling();
            setPhase('idle');
            return;
          }
          if (state.phase === 'playing') handleAudioFailure();
        });
      }
    }

    function applyPendingSeek() {
      if (state.pendingSeek == null) return;
      var t = state.pendingSeek;
      state.pendingSeek = null;
      if (!isFinite(t)) return;
      try {
        var dur = audio.duration;
        if (isFinite(dur) && dur > 0) t = Math.min(t, Math.max(0, dur - 0.05));
        state.seekingLock = true;
        audio.currentTime = t;
        window.clearTimeout(state.seekingLockTimer);
        state.seekingLockTimer = window.setTimeout(function () { state.seekingLock = false; }, 350);
      } catch (e) {
        state.seekingLock = false;
      }
    }

    function startPlaybackAtLive(data, opts) {
      applyServerData(data);
      if (!state.live) return false;
      var block = state.block;
      var now = serverNow();
      var dur = Number(block.durationSec) || 0;
      var offset = Math.max(0, Math.min(now - (Number(block.startsAt) || 0), Math.max(0, dur - 0.03)));
      var idx = findItemIndex(block.items, offset);
      if (idx < 0) return false;
      if (!opts || opts.resetRetry !== false) {
        state.itemRetry = 0;
        state.lastFailedKey = '';
      }
      playItem(idx, offset, true);
      return true;
    }

    function currentItemKey(block) {
      if (!block || !Array.isArray(block.items) || !block.items.length) return '';
      var now = serverNow();
      var dur = Number(block.durationSec) || 0;
      var offset = Math.max(0, Math.min(now - (Number(block.startsAt) || 0), Math.max(0, dur - 0.03)));
      var idx = findItemIndex(block.items, offset);
      var item = block.items[idx < 0 ? 0 : idx];
      return String(block.id || '') + '|' + String(item && item.id || '');
    }

    function handleAudioFailure() {
      if (state.phase !== 'playing' && state.phase !== 'loading') return;
      if (state.itemRetry >= 1) {
        state.lastFailedKey = currentItemKey(state.block);
        stopAudio();
        setPhase('error');
        return;
      }
      state.itemRetry += 1;
      fetchNow()
        .then(function (data) {
          if (!data.live) {
            stopAudio();
            state.live = false;
            state.block = null;
            setPhase('off');
            return;
          }
          if (!startPlaybackAtLive(data, { resetRetry: false })) {
            stopAudio();
            setPhase('error');
          }
        })
        .catch(function () {
          stopAudio();
          setPhase('error');
        });
    }

    // ------------------------------------------------------------------ Timers
    function handleBlockEnd() {
      if (state.fetchingBlock) return;
      state.fetchingBlock = true;
      fetchNow()
        .then(function (data) {
          state.fetchingBlock = false;
          state.blockRetry = 0;
          if (!data.live) {
            stopAudio();
            state.live = false;
            state.block = null;
            setPhase('off');
            return;
          }
          if (state.phase !== 'playing') return;
          startPlaybackAtLive(data);
        })
        .catch(function () {
          state.fetchingBlock = false;
          state.blockRetry += 1;
          if (state.blockRetry >= 4) {
            stopAudio();
            setPhase('error');
            return;
          }
          window.setTimeout(function () {
            if (state.phase === 'playing') handleBlockEnd();
          }, 900);
        });
    }

    function tick() {
      if (state.phase !== 'playing' || !state.block) return;
      var block = state.block;
      var now = serverNow();
      if (now >= (Number(block.endsAt) || 0) - 0.03) {
        handleBlockEnd();
        return;
      }
      var offset = now - (Number(block.startsAt) || 0);
      if (offset < 0) return;
      var idx = findItemIndex(block.items, offset);
      if (idx < 0) {
        handleBlockEnd();
        return;
      }
      if (idx !== state.itemIndex || !state.item) {
        playItem(idx, offset, false);
        return;
      }
      var item = block.items[idx];
      var raw = offset - (Number(item.startSec) || 0);
      var fadeOut = Number(item.fadeOutSec) || 0;
      if (fadeOut > 0 && state.gainNode && !state.fadeDone) {
        var remaining = (Number(item.duration) || 0) - raw;
        if (remaining <= fadeOut + 0.03) {
          state.fadeDone = true;
          rampGain(0, Math.max(0.06, remaining));
        }
      }
      if (audio.readyState >= 2 && !audio.seeking && !state.seekingLock) {
        var expected = item.loop ? raw % (Number(item.fileDuration) || 20) : raw;
        var drift = audio.currentTime - expected;
        if (item.loop) {
          var fd = Number(item.fileDuration) || 20;
          if (Math.abs(drift) > 1.5) {
            drift = ((drift + fd * 1.5) % fd) - fd * 0.5;
            if (Math.abs(drift) > 1.5) {
              state.seekingLock = true;
              try { audio.currentTime = expected; } catch (e) {}
              window.clearTimeout(state.seekingLockTimer);
              state.seekingLockTimer = window.setTimeout(function () { state.seekingLock = false; }, 350);
            }
          }
        } else if (Math.abs(drift) > 1.5) {
          state.seekingLock = true;
          try { audio.currentTime = Math.max(0, expected); } catch (e) {}
          window.clearTimeout(state.seekingLockTimer);
          state.seekingLockTimer = window.setTimeout(function () { state.seekingLock = false; }, 350);
        }
      }
      updateProgress(offset, block);
    }

    function periodicSync() {
      if (!state.engaged) return;
      if (state.phase === 'off') return; // waiting poll handles off
      if (state.phase === 'idle' || state.phase === 'loading') return;
      fetchNow()
        .then(function (data) {
          if (!state.engaged) return;
          if (!data.live) {
            if (state.phase !== 'off') {
              stopAudio();
              state.live = false;
              state.block = null;
              state.waiting = false;
              stopWaitPolling();
              setPhase('off');
            }
            return;
          }
          if (state.phase === 'playing') {
            var block = state.block;
            var expired = !block || serverNow() >= (Number(block.endsAt) || 0) - 0.05;
            var changed = !block || block.id !== data.block.id;
            if (expired || changed) {
              startPlaybackAtLive(data);
            }
          } else if (state.phase === 'paused') {
            // Keep the block metadata fresh for the footer, never auto-resume a user pause.
            state.block = data.block;
            render();
          } else if (state.phase === 'error') {
            // Auto-heal after a temporary outage or a missing file, but do not hammer a
            // track that just failed: only retry when live playback moved on.
            applyServerData(data);
            if (!state.block) return;
            if (currentItemKey(state.block) === state.lastFailedKey) return;
            state.itemRetry = 0;
            state.blockRetry = 0;
            if (!startPlaybackAtLive(data)) {
              state.lastFailedKey = currentItemKey(state.block);
              stopAudio();
              setPhase('error');
            }
          }
        })
        .catch(function () {
          // Network hiccup: keep playing the already loaded segment; tick will retry at its end.
        });
    }

    function startWaitPolling() {
      if (state.waitTimer) return;
      state.waitTimer = window.setInterval(function () {
        if (!state.waiting || state.phase !== 'off') return;
        fetchNow()
          .then(function (data) {
            if (!state.waiting || !data.live) return;
            state.waiting = false;
            stopWaitPolling();
            if (state.engaged) {
              state.phase = 'loading';
              render();
              if (!startPlaybackAtLive(data)) setPhase('idle');
            } else {
              applyServerData(data);
              setPhase('idle');
            }
          })
          .catch(function () {});
      }, 12000);
    }

    function stopWaitPolling() {
      if (state.waitTimer) {
        window.clearInterval(state.waitTimer);
        state.waitTimer = 0;
      }
    }

    function connectFromUser(fromClick) {
      if (state.connecting) return;
      state.connecting = true;
      state.waiting = false;
      if (!state.connectedOnce || state.phase === 'idle' || state.phase === 'error') setPhase('loading');
      fetchNow()
        .then(function (data) {
          state.connecting = false;
          if (!data.live) {
            stopAudio();
            state.live = false;
            state.block = null;
            setPhase('off');
            if (fromClick) {
              // The listener already tapped Play: start automatically when the broadcast appears.
              state.waiting = true;
              render();
              startWaitPolling();
            }
            return;
          }
          state.waiting = false;
          stopWaitPolling();
          if (!startPlaybackAtLive(data)) {
            stopAudio();
            setPhase('error');
          }
        })
        .catch(function () {
          state.connecting = false;
          stopAudio();
          setPhase('error');
        });
    }

    function onPlayClick() {
      if (state.phase === 'loading') return;
      if (state.phase === 'playing') {
        // Pause. Resume always jumps back to live.
        audio.pause();
        state.waiting = false;
        stopWaitPolling();
        setPhase('paused');
        return;
      }
      state.engaged = true;
      ensureGraph();
      unlockAudio();
      resumeContext();
      state.itemRetry = 0;
      state.blockRetry = 0;
      connectFromUser(true);
    }

    function onVolumeInput() {
      var v = Number(elVolume.value);
      if (!isFinite(v)) return;
      state.volume = Math.max(0, Math.min(1, v / 100));
      if (state.gainNode && state.audioCtx) {
        try {
          state.gainNode.gain.cancelScheduledValues(state.audioCtx.currentTime);
          state.gainNode.gain.setTargetAtTime(state.volume, state.audioCtx.currentTime, 0.03);
        } catch (e) {}
      } else {
        audio.volume = state.volume;
      }
    }

    // ------------------------------------------------------------------ Events
    audio.addEventListener('loadedmetadata', function () {
      applyPendingSeek();
    });
    audio.addEventListener('playing', function () {
      state.itemRetry = 0;
      state.blockRetry = 0;
      state.lastFailedKey = '';
      rootEl.classList.remove('is-buffering');
      if (state.phase === 'loading' || state.phase === 'paused') {
        setPhase('playing');
      } else if (state.phase === 'playing') {
        render();
      }
      startAnalyserLoop();
    });
    audio.addEventListener('waiting', function () {
      rootEl.classList.add('is-buffering');
    });
    audio.addEventListener('stalled', function () {
      rootEl.classList.add('is-buffering');
    });
    audio.addEventListener('ended', function () {
      if (state.phase !== 'playing') return;
      tick();
    });
    audio.addEventListener('error', function () {
      if (!state.engaged) return;
      if (state.phase === 'playing' || state.phase === 'loading') handleAudioFailure();
    });

    elPlay.addEventListener('click', onPlayClick);
    elVolume.addEventListener('input', onVolumeInput);

    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'visible' && state.engaged && state.phase === 'playing') {
        // Resync immediately after tab/app switch.
        periodicSync();
      }
    });

    // Initial check: show "Эфир уже идёт" / "Эфир скоро вернётся" without consuming a play gesture.
    fetchNow()
      .then(function (data) {
        applyServerData(data);
        if (state.block) state.phase = 'idle';
        state.ready = true;
        if (state.phase === 'idle') {
          if (data.live) setPhase('idle');
          else setPhase('off');
        }
      })
      .catch(function () {
        state.ready = true;
        // Stay in idle: the listener can retry with the play button.
      });

    window.setInterval(tick, 160);
    state.pollTimer = window.setInterval(periodicSync, 60000);

    // Media Session metadata
    if ('mediaSession' in navigator) {
      try {
        navigator.mediaSession.setActionHandler('play', function () {
          if (state.phase !== 'playing') onPlayClick();
        });
        navigator.mediaSession.setActionHandler('pause', function () {
          if (state.phase === 'playing') onPlayClick();
        });
      } catch (e) {}
    }

    var lastMediaKey = '';
    function updateMediaSession() {
      if (!('mediaSession' in navigator) || !window.MediaMetadata) return;
      if (state.phase === 'playing' && state.item) {
        var key = state.item.id + '|' + state.item.title;
        if (key === lastMediaKey) return;
        lastMediaKey = key;
        try {
          var artwork = [];
          if (homeUrl) {
            try {
              artwork.push({ src: new URL('/icon-512.png', homeUrl).href, sizes: '512x512', type: 'image/png' });
            } catch (e) {}
          }
          var mediaArtist = 'Точка Звучит • Музыка';
          if (state.item.kind === 'speech') {
            mediaArtist = state.item.capsuleKind === 'analysis' ? 'Точка Звучит • Разбор' : 'Точка Звучит • Новости';
          } else if (state.item.artist) {
            mediaArtist = state.item.artist + ' • Точка Звучит';
          }
          navigator.mediaSession.metadata = new window.MediaMetadata({
            title: state.item.title || 'Точка Звучит',
            artist: mediaArtist,
            album: 'Точка Звучит',
            artwork: artwork,
          });
          navigator.mediaSession.playbackState = 'playing';
        } catch (e) {}
      } else if (state.phase === 'paused') {
        try { navigator.mediaSession.playbackState = 'paused'; } catch (e) {}
      }
    }
    window.setInterval(updateMediaSession, 1000);

    render();
    return {
      root: rootEl,
      state: state,
      destroy: function () {
        stopAudio();
        stopWaitPolling();
        window.clearInterval(state.pollTimer);
        try { audio.pause(); } catch (e) {}
      },
    };
  }

  var instances = [];
  var seen = typeof WeakSet !== 'undefined' ? new WeakSet() : null;

  function init(scope) {
    var root = scope || document;
    var nodes = [];
    if (root.nodeType === 1 && root.matches && root.matches('[data-tochka-zvuchit]')) nodes.push(root);
    if (root.querySelectorAll) {
      var found = root.querySelectorAll('[data-tochka-zvuchit]');
      for (var i = 0; i < found.length; i++) nodes.push(found[i]);
    }
    for (var j = 0; j < nodes.length; j++) {
      var el = nodes[j];
      if (seen) {
        if (seen.has(el)) continue;
        seen.add(el);
      } else if (el.getAttribute('data-tz-init') === '1') {
        continue;
      }
      el.setAttribute('data-tz-init', '1');
      var player = createPlayer(el);
      if (player) instances.push(player);
    }
    return instances.length;
  }

  function boot() {
    init(document);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.TochkaZvuchit = {
    version: VERSION,
    init: init,
    instances: instances,
    apiBase: function (el) { return resolveApiBase(el || document.querySelector('[data-tochka-zvuchit]') || document.body); },
  };
})();
