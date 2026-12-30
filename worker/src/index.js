// Точка Звучит — Cloudflare Worker API + статика сайта
// Public: /api/health, /api/now, /api/audio/capsule/:id.m4a, /api/audio/music/:id.m4a
// Admin (ADMIN_TOKEN): /api/admin/status|start|stop|rebuild|emergency
// Pipeline (PIPELINE_TOKEN): /api/pipeline/check|ingest|rebuild|music|music/check|music/upload|report
// Static site files (public/) are served by the Worker ASSETS binding.

import { isAdmin, isPipeline, randomId } from './auth.js';
import { dispatchWorkflow } from './github.js';
import {
  CORS_HEADERS,
  HttpError,
  corsHeaders,
  errorJson,
  json,
  methodNotAllowed,
  preflight,
  readJson,
} from './http.js';
import {
  HISTORY_WINDOW_SEC,
  STATION,
  assetsBase,
  buildNowResponse,
  getManifest,
  getSettings,
  insertLaunchSegment,
  logEvent,
  rebuildSchedule,
  setSetting,
  setSettings,
  storeManifest,
} from './store.js';
import { manifestSummary, normalizeManifest } from './manifest.js';
import { extractSpeech, parsePayload } from './schedule.js';
import { DAYPARTS, SEGMENT_SEC, analysisSlotsFor, slotKindFor, slotLabel } from './time.js';

const VERSION = '1.0.0';
const SEGMENT_LIMIT_INGEST = 6;

export default {
  async fetch(request, env, ctx) {
    try {
      return await handleRequest(request, env, ctx);
    } catch (err) {
      if (err instanceof HttpError) {
        return errorJson(err.status, err.code, err.message, err.details);
      }
      console.error('unhandled error', err && err.stack ? err.stack : err);
      return errorJson(500, 'server_error', 'Внутренняя ошибка сервера');
    }
  },
  async scheduled(event, env, ctx) {
    // Cloudflare Cron Trigger: страховка на случай, если cron GitHub Actions задерживается
    // или не срабатывает. Дублирующие запуски безопасны: конвейеры идемпотентны.
    ctx.waitUntil(handleScheduled(event, env));
  },
};

// Страховка на случай, если cron GitHub/Cloudflare в окружении не срабатывает:
// обычные запросы к /api/now или /api/health (плеер опрашивает /api/now раз в минуту)
// раз в 10 минут инициируют dispatch нужного workflow. Захват слота — атомарным
// UPSERT в D1, поэтому параллельные запросы не создают дублей. В обычной среде,
// где cron работает, лишние dispatch просто пропускаются конвейерами (идемпотентны).
let autoDispatchMemoryAt = 0;

async function claimAutoSlot(db, key, bucket, now) {
  try {
    const res = await db
      .prepare(
        `INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
         ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
         WHERE settings.value != excluded.value`,
      )
      .bind(key, String(bucket), now)
      .run();
    return Number(res?.meta?.changes || 0) > 0;
  } catch {
    return false;
  }
}

async function maybeAutoDispatch(env, ctx, now) {
  try {
    if (!env?.GITHUB_TOKEN || !env?.GITHUB_REPO || !env?.DB) return;
    if (now - autoDispatchMemoryAt < 25) return;
    autoDispatchMemoryAt = now;
    const tasks = [];
    const newsBucket = Math.floor(now / 600);
    if (await claimAutoSlot(env.DB, 'auto_news_bucket', newsBucket, now)) {
      tasks.push(['news.yml', { reason: 'auto-traffic-10min' }]);
    }
    const minute = Math.floor((now % 3600) / 60);
    if (minute >= 10 && minute < 20) {
      const bucket = `a1:${Math.floor(now / 1800)}`;
      if (await claimAutoSlot(env.DB, 'auto_analysis_bucket', bucket, now)) tasks.push(['analysis.yml', { reason: 'auto-traffic-10' }]);
    } else if (minute >= 40 && minute < 50) {
      const bucket = `a2:${Math.floor(now / 1800)}`;
      if (await claimAutoSlot(env.DB, 'auto_analysis_bucket', bucket, now)) tasks.push(['analysis.yml', { reason: 'auto-traffic-40' }]);
    }
    const hour = Math.floor((now % 86400) / 3600);
    if (hour >= 1 && hour < 4) {
      const day = new Date(now * 1000).toISOString().slice(0, 10);
      if (await claimAutoSlot(env.DB, 'auto_music_day', day, now)) tasks.push(['music.yml', { reason: 'auto-traffic-daily' }]);
    }
    for (const [workflow, inputs] of tasks) {
      ctx.waitUntil(dispatchAndRecord(env.DB, env, workflow, inputs, now));
    }
  } catch (err) {
    console.error('auto dispatch failed', err && err.message ? err.message : err);
  }
}

async function handleScheduled(event, env) {
  try {
    const now = nowSec();
    const cron = String(event?.cron || '');
    const minute = new Date(now * 1000).getUTCMinutes();
    const jobs = [];
    if (cron === '15 1 * * *') {
      const day = new Date(now * 1000).toISOString().slice(0, 10);
      if (await claimAutoSlot(env.DB, 'auto_music_day', day, now)) jobs.push(['music.yml', { reason: 'cron-cloudflare' }]);
    } else {
      const newsBucket = Math.floor(now / 600);
      if (await claimAutoSlot(env.DB, 'auto_news_bucket', newsBucket, now)) jobs.push(['news.yml', { reason: 'cron-cloudflare' }]);
      // Те же ключи, что у авто-запуска по трафику: исключает дублирование.
      if (minute >= 10 && minute < 20) {
        if (await claimAutoSlot(env.DB, 'auto_analysis_bucket', `a1:${Math.floor(now / 1800)}`, now)) {
          jobs.push(['analysis.yml', { reason: 'cron-cloudflare' }]);
        }
      } else if (minute >= 40 && minute < 50) {
        if (await claimAutoSlot(env.DB, 'auto_analysis_bucket', `a2:${Math.floor(now / 1800)}`, now)) {
          jobs.push(['analysis.yml', { reason: 'cron-cloudflare' }]);
        }
      }
    }
    for (const [workflow, inputs] of jobs) {
      const result = await dispatchAndRecord(env.DB, env, workflow, inputs, now);
      if (!result.ok) console.error('scheduled dispatch failed', workflow, result.message || result.reason || result.status);
    }
  } catch (err) {
    console.error('scheduled handler failed', err && err.message ? err.message : err);
  }
}

async function handleRequest(request, env, ctx) {
  const url = new URL(request.url);
  const method = request.method.toUpperCase();
  if (method === 'OPTIONS') return preflight();

  const path = url.pathname.replace(/\/+$/, '') || '/';

  if (path === '/' && method === 'GET') {
    return json({ name: 'Точка Звучит API', version: VERSION, station: STATION });
  }

  if (path === '/api/health' && method === 'GET') {
    if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(maybeAutoDispatch(env, ctx, nowSec()));
    return json({ ok: true, version: VERSION, now: Math.floor(Date.now() / 1000), station: STATION.name });
  }

  if (path === '/api/now') {
    if (method !== 'GET') return methodNotAllowed('GET, OPTIONS');
    if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(maybeAutoDispatch(env, ctx, nowSec()));
    try {
      const data = await buildNowResponse(env.DB, env, Math.floor(Date.now() / 1000));
      return json(data);
    } catch (err) {
      console.error('now failed', err && err.stack ? err.stack : err);
      return errorJson(503, 'state_unavailable', 'Эфир временно недоступен');
    }
  }

  if (
    path.startsWith('/api/audio/capsule/') ||
    path.startsWith('/api/audio/music/') ||
    path.startsWith('/api/audio/preview/')
  ) {
    if (method !== 'GET' && method !== 'HEAD') return methodNotAllowed('GET, HEAD, OPTIONS');
    return handleKvAudio(request, env, path);
  }

  if (path === '/api/credits' && method === 'GET') {
    return handleCredits(env);
  }

  // ---------- Pipeline API ----------
  if (path === '/api/pipeline/check') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineCheck(request, env);
  }
  if (path === '/api/pipeline/ingest') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineIngest(request, env);
  }
  if (path === '/api/pipeline/rebuild') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    if (!(await isPipeline(request, env)) && !(await isAdmin(request, env))) {
      return errorJson(401, 'unauthorized', 'Нужен PIPELINE_TOKEN или ADMIN_TOKEN');
    }
    return handlePipelineRebuild(request, env);
  }
  if (path === '/api/pipeline/article') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineArticle(request, env);
  }
  if (path === '/api/pipeline/llm') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineLlm(request, env);
  }
  if (path === '/api/pipeline/music') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineMusic(request, env);
  }
  if (path === '/api/pipeline/music/check') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineMusicCheck(request, env);
  }
  if (path === '/api/pipeline/music/upload') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineMusicUpload(request, env);
  }
  if (path === '/api/pipeline/report') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineReport(request, env);
  }
  if (path === '/api/pipeline/voice-preview') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requirePipeline(request, env);
    return handlePipelineVoicePreview(request, env);
  }

  // ---------- Admin API ----------
  if (path === '/api/admin/status') {
    if (method !== 'GET') return methodNotAllowed('GET, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminStatus(request, env);
  }
  if (path === '/api/admin/start') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminStart(request, env);
  }
  if (path === '/api/admin/stop') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminStop(request, env);
  }
  if (path === '/api/admin/rebuild') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminRebuild(request, env);
  }
  if (path === '/api/admin/emergency') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminEmergency(request, env);
  }
  if (path === '/api/admin/analysis') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminAnalysisSettings(request, env);
  }
  if (path === '/api/admin/capsules') {
    if (method !== 'GET') return methodNotAllowed('GET, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminCapsules(request, env);
  }
  if (path === '/api/admin/voice-preview') {
    if (method !== 'POST') return methodNotAllowed('POST, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminVoicePreview(request, env);
  }
  const previewStatus = /^\/api\/admin\/voice-preview\/(pv_[a-z0-9]{8,24})$/.exec(path);
  if (previewStatus) {
    if (method !== 'GET') return methodNotAllowed('GET, OPTIONS');
    await requireAdmin(request, env);
    return handleAdminVoicePreviewStatus(request, env, previewStatus[1]);
  }

  return errorJson(404, 'not_found', 'Маршрут не найден');
}

async function requireAdmin(request, env) {
  if (!(await isAdmin(request, env))) {
    throw new HttpError(401, 'unauthorized', 'Неверный или отсутствующий токен администратора');
  }
}

async function requirePipeline(request, env) {
  if (!(await isPipeline(request, env))) {
    throw new HttpError(401, 'unauthorized', 'Неверный или отсутствующий PIPELINE_TOKEN');
  }
}

function nowSec() {
  return Math.floor(Date.now() / 1000);
}

// ---------------------------------------------------------------------------
// Audio (KV + HTTP Range)
// ---------------------------------------------------------------------------

function parseRange(header, size) {
  if (!header) return null;
  const m = /^bytes=(\d*)-(\d*)$/.exec(String(header).trim());
  if (!m || (m[1] === '' && m[2] === '')) return 'invalid';
  let start;
  let end;
  if (m[1] === '') {
    const suffix = Number(m[2]);
    if (!Number.isFinite(suffix) || suffix <= 0) return 'invalid';
    start = Math.max(0, size - suffix);
    end = size - 1;
  } else {
    start = Number(m[1]);
    end = m[2] === '' ? size - 1 : Math.min(Number(m[2]), size - 1);
  }
  if (!Number.isFinite(start) || !Number.isFinite(end) || start > end || start >= size || start < 0) return 'invalid';
  return { start, end };
}

async function handleKvAudio(request, env, path) {
  const capsule = /^\/api\/audio\/capsule\/([A-Za-z0-9_-]{1,80})\.m4a$/.exec(path);
  const music = capsule ? null : /^\/api\/audio\/music\/([A-Za-z0-9][A-Za-z0-9_-]{0,80})\.m4a$/.exec(path);
  const preview = capsule || music ? null : /^\/api\/audio\/preview\/(pv_[a-z0-9]{8,24})\.m4a$/.exec(path);
  const id = capsule ? capsule[1] : music ? music[1] : preview ? preview[1] : null;
  if (!id) return errorJson(404, 'not_found', 'Аудио не найдено');
  if (!env.CAPSULES) return errorJson(503, 'kv_unavailable', 'Хранилище аудио не настроено');
  const key = capsule ? `capsule:${id}` : preview ? `preview:${id}:audio` : `music:${id}`;
  let buf;
  try {
    buf = await env.CAPSULES.get(key, 'arrayBuffer');
  } catch (err) {
    console.error('kv get failed', err && err.message ? err.message : err);
    return errorJson(503, 'kv_unavailable', 'Хранилище аудио временно недоступно');
  }
  if (!buf) return errorJson(404, 'not_found', 'Аудио не найдено');

  const bytes = new Uint8Array(buf);
  const size = bytes.byteLength;
  const baseHeaders = corsHeaders({
    'Content-Type': 'audio/mp4',
    'Accept-Ranges': 'bytes',
    'Cache-Control': preview ? 'private, no-store' : 'public, max-age=31536000, immutable',
    'Cross-Origin-Resource-Policy': 'cross-origin',
    'X-Content-Type-Options': 'nosniff',
    'Content-Disposition': 'inline',
  });
  const range = parseRange(request.headers.get('Range'), size);
  const isHead = request.method.toUpperCase() === 'HEAD';

  if (range === 'invalid') {
    return new Response(null, {
      status: 416,
      headers: corsHeaders({ ...baseHeaders, 'Content-Range': `bytes */${size}`, 'Cache-Control': 'no-store' }),
    });
  }
  if (range) {
    const chunk = bytes.subarray(range.start, range.end + 1);
    const headers = {
      ...baseHeaders,
      'Content-Range': `bytes ${range.start}-${range.end}/${size}`,
      'Content-Length': String(chunk.byteLength),
    };
    return new Response(isHead ? null : chunk, { status: 206, headers });
  }
  return new Response(isHead ? null : bytes, {
    status: 200,
    headers: { ...baseHeaders, 'Content-Length': String(size) },
  });
}

async function handleCredits(env) {
  const settings = await getSettings(env.DB);
  const manifest = await getManifest(env.DB, env, settings);
  return json({
    ok: true,
    station: STATION.name,
    updatedAt: manifest.updatedAt || null,
    licenses: {
      music: 'Только CC0 и CC BY (атрибуция указана у каждого трека)',
      speech:
        'Озвучка: edge-tts (нейроголоса Microsoft, бесплатный неофициальный доступ) — основной движок; резерв: Silero TTS v5 (CC BY-NC 4.0) и Piper (CC0/CC BY голоса)',
      analysis: 'Разборы подготовлены с помощью ИИ по материалам портала tochka.by; ссылки на источники указаны в плеере и админке',
    },
    tracks: manifest.tracks.map((t) => ({
      id: t.id,
      title: t.title,
      artist: t.artist || '',
      source: t.source || 'Jamendo',
      sourceUrl: t.sourceUrl || null,
      license: t.license || '',
      licenseUrl: t.licenseUrl || null,
      daypart: t.daypart || 'day',
    })),
  });
}

// ---------------------------------------------------------------------------
// GitHub workflow dispatch
// ---------------------------------------------------------------------------

async function dispatchAndRecord(db, env, workflow, inputs, now) {
  const result = await dispatchWorkflow(env, workflow, inputs);
  const record = {
    at: now,
    workflow,
    ok: Boolean(result.ok),
    skipped: Boolean(result.skipped),
    status: result.status ?? null,
    message: result.message || null,
    reason: result.reason || null,
  };
  try {
    await setSetting(db, 'last_dispatch', JSON.stringify(record), now);
  } catch {
    // non-critical
  }
  return result;
}

// ---------------------------------------------------------------------------
// Admin handlers
// ---------------------------------------------------------------------------

async function handleAdminStart(request, env) {
  const db = env.DB;
  const body = await readJson(request, 16 * 1024);
  const now = nowSec();
  const settings = await getSettings(db);
  const wasEnabled = settings.enabled === '1';
  const wantEmergency = body.emergency === true || body.mode === 'emergency';
  let mode;
  let launch = null;

  if (!wasEnabled) {
    mode = wantEmergency ? 'emergency' : 'live';
    if (!wantEmergency) {
      launch = await insertLaunchSegment(db, env, now);
    }
    await setSettings(
      db,
      [
        ['enabled', '1'],
        ['mode', mode],
        ['started_at', String(now)],
      ],
      now,
    );
  } else {
    if (wantEmergency) mode = 'emergency';
    else if (body.mode === 'live') mode = 'live';
    else mode = settings.mode === 'emergency' ? 'emergency' : 'live';
    if (mode !== (settings.mode || 'live')) {
      await setSettings(db, [['mode', mode]], now);
    }
  }

  await logEvent(
    db,
    {
      source: 'admin',
      level: 'info',
      message: !wasEnabled
        ? `Эфир запущен (${mode === 'emergency' ? 'аварийный режим' : 'полный эфир'})`
        : 'Команда «Запустить эфир» при уже работающем эфире',
      data: { wasEnabled, mode, launchId: launch?.id || null },
    },
    now,
  );

  let rebuild = null;
  try {
    rebuild = await rebuildSchedule(db, env, { now, source: 'admin-start' });
  } catch (err) {
    console.error('rebuild after start failed', err && err.message ? err.message : err);
    rebuild = { error: String(err?.message || err).slice(0, 240) };
  }

  const dispatch =
    body.dispatch === false
      ? { ok: false, skipped: true, reason: 'disabled', message: 'Запуск новостей отключён параметром запроса' }
      : await dispatchAndRecord(db, env, 'news.yml', { reason: 'admin-start' }, now);

  return json({
    ok: true,
    started: !wasEnabled,
    alreadyLive: wasEnabled,
    mode,
    launch: launch ? { id: launch.id, startsAt: launch.startsAt, endsAt: launch.endsAt } : null,
    rebuild,
    dispatch,
  });
}

async function handleAdminStop(request, env) {
  const db = env.DB;
  const now = nowSec();
  const settings = await getSettings(db);
  await setSettings(db, [['enabled', '0']], now);
  await logEvent(
    db,
    {
      source: 'admin',
      level: 'warn',
      message: 'Эфир остановлен',
      data: { wasEnabled: settings.enabled === '1' },
    },
    now,
  );
  return json({ ok: true, live: false, mode: 'off', message: 'Эфир остановлен' });
}

async function handleAdminRebuild(request, env) {
  const db = env.DB;
  const body = await readJson(request, 16 * 1024);
  const now = nowSec();
  const rebuild = await rebuildSchedule(db, env, { now, source: 'admin-rebuild', horizonSec: 24 * 3600 });
  let dispatch = null;
  if (body.dispatch !== false) {
    dispatch = await dispatchAndRecord(db, env, 'news.yml', { reason: 'admin-rebuild' }, now);
  }
  return json({ ok: true, rebuild, dispatch });
}

async function handleAdminEmergency(request, env) {
  const db = env.DB;
  const body = await readJson(request, 16 * 1024);
  if (typeof body.enabled !== 'boolean') {
    throw new HttpError(400, 'invalid_request', 'Поле enabled должно быть true или false');
  }
  const now = nowSec();
  const settings = await getSettings(db);
  const wasEnabled = settings.enabled === '1';

  if (body.enabled) {
    const entries = [['mode', 'emergency']];
    if (!wasEnabled) {
      entries.push(['enabled', '1'], ['started_at', String(now)]);
    }
    await setSettings(db, entries, now);
    await logEvent(
      db,
      {
        source: 'admin',
        level: 'warn',
        message: wasEnabled ? 'Включён аварийный режим: только музыка' : 'Эфир запущен сразу в аварийном режиме: только музыка',
        data: { wasEnabled },
      },
      now,
    );
    let rebuild = null;
    try {
      rebuild = await rebuildSchedule(db, env, { now, source: 'admin-emergency' });
    } catch (err) {
      rebuild = { error: String(err?.message || err).slice(0, 240) };
    }
    return json({ ok: true, enabled: true, mode: 'emergency', started: !wasEnabled, rebuild });
  }

  await setSettings(db, [['mode', 'live']], now);
  await logEvent(
    db,
    {
      source: 'admin',
      level: 'info',
      message: 'Аварийный режим выключен, эфир возвращается к обычной сетке',
      data: { wasEnabled },
    },
    now,
  );
  let rebuild = null;
  try {
    rebuild = await rebuildSchedule(db, env, { now, source: 'admin-emergency-off' });
  } catch (err) {
    rebuild = { error: String(err?.message || err).slice(0, 240) };
  }
  let dispatch = null;
  if (wasEnabled) {
    dispatch = await dispatchAndRecord(db, env, 'news.yml', { reason: 'emergency-off' }, now);
  }
  return json({ ok: true, enabled: wasEnabled, mode: 'live', rebuild, dispatch });
}

async function handleAdminAnalysisSettings(request, env) {
  const db = env.DB;
  const body = await readJson(request, 16 * 1024);
  const now = nowSec();
  const settings = await getSettings(db);
  const entries = [];
  if (body.frequency !== undefined) {
    const frequency = String(body.frequency);
    if (!['hourly', 'twice', 'off'].includes(frequency)) {
      throw new HttpError(400, 'invalid_request', 'frequency должен быть hourly, twice или off');
    }
    entries.push(['analysis_frequency', frequency]);
  }
  if (body.format !== undefined) {
    const format = String(body.format);
    if (!['dialogue', 'monologue'].includes(format)) {
      throw new HttpError(400, 'invalid_request', 'format должен быть dialogue или monologue');
    }
    entries.push(['analysis_format', format]);
  }
  if (!entries.length) throw new HttpError(400, 'invalid_request', 'Передайте frequency и/или format');
  await setSettings(db, entries, now);
  const updated = { ...settings, ...Object.fromEntries(entries) };
  await logEvent(
    db,
    {
      source: 'admin',
      level: 'info',
      message: `Настройки разбора: формат ${updated.analysis_format || 'dialogue'}, частота ${updated.analysis_frequency || 'hourly'}`,
      data: {
        format: updated.analysis_format || 'dialogue',
        frequency: updated.analysis_frequency || 'hourly',
        slots: analysisSlotsFor(updated),
      },
    },
    now,
  );
  let rebuild = null;
  try {
    rebuild = await rebuildSchedule(db, env, { now, source: 'admin-analysis-settings' });
  } catch (err) {
    rebuild = { error: String(err?.message || err).slice(0, 240) };
  }
  let dispatch = null;
  if (body.dispatch !== false && (updated.analysis_frequency || 'hourly') !== 'off') {
    dispatch = await dispatchAndRecord(db, env, 'analysis.yml', { reason: 'admin-settings' }, now);
  }
  return json({
    ok: true,
    analysis: {
      format: updated.analysis_format || 'dialogue',
      frequency: updated.analysis_frequency || 'hourly',
      slots: analysisSlotsFor(updated),
    },
    rebuild,
    dispatch,
  });
}

// ---------------------------------------------------------------------------
// Admin: прослушивание (архив + будущий эфир + запас) и голосовая лаборатория
// ---------------------------------------------------------------------------

function parseJsonArray(raw) {
  try {
    const value = JSON.parse(raw || '[]');
    return Array.isArray(value) ? value : [];
  } catch {
    return [];
  }
}

function capsuleViewFromRow(row) {
  return {
    id: row.id,
    kind: row.kind,
    title: row.title,
    text: String(row.text || ''),
    rubric: row.rubric || null,
    voice: row.voice || null,
    duration: Number(row.duration) || 0,
    link: row.link || null,
    sources: parseJsonArray(row.sources),
    createdAt: Number(row.created_at) || 0,
    publishedAt: row.published_at ? Number(row.published_at) : null,
    active: Number(row.active) !== 0,
    audioUrl: `/api/audio/capsule/${encodeURIComponent(row.id)}.m4a`,
  };
}

function matchesCapsuleFilters(capsule, kindFilter, q) {
  if (kindFilter && capsule.kind !== kindFilter) return false;
  if (!q) return true;
  const hay = `${capsule.title || ''}\n${capsule.text || ''}\n${capsule.rubric || ''}`.toLowerCase();
  return hay.includes(q);
}

function estimateWaitingSlots(waiting, fromStart, settings) {
  const slots = analysisSlotsFor(settings);
  const need = new Map();
  for (const row of waiting) need.set(row.kind, (need.get(row.kind) || 0) + 1);
  const next = new Map();
  for (const [kind, count] of need) {
    const list = [];
    const limit = fromStart + 7 * 86400;
    for (let s = fromStart; s < limit && list.length < count; s += SEGMENT_SEC) {
      if (slotKindFor(s, slots) === kind) list.push(s);
    }
    next.set(kind, list);
  }
  const used = new Map();
  return waiting.map((row) => {
    const idx = used.get(row.kind) || 0;
    used.set(row.kind, idx + 1);
    const list = next.get(row.kind) || [];
    return list[idx] || null;
  });
}

async function handleAdminCapsules(request, env) {
  const url = new URL(request.url);
  const view = url.searchParams.get('view') === 'upcoming' ? 'upcoming' : 'archive';
  const kindParam = url.searchParams.get('kind') || '';
  const kindFilter = ['main', 'digest', 'analysis'].includes(kindParam) ? kindParam : '';
  const q = cleanString(url.searchParams.get('q'), 80).toLowerCase();
  const now = nowSec();
  const db = env.DB;

  const [capsRes, segRes, settings] = await Promise.all([
    db
      .prepare(
        `SELECT id, kind, title, text, rubric, voice, duration, link, sources, created_at, published_at, active
         FROM capsules ORDER BY created_at DESC, id DESC`,
      )
      .all(),
    db
      .prepare(
        `SELECT id, starts_at, ends_at, kind, payload FROM segments
         WHERE kind = 'regular' AND ends_at >= ? ORDER BY starts_at ASC`,
      )
      .bind(now - HISTORY_WINDOW_SEC)
      .all(),
    getSettings(db),
  ]);
  const rows = capsRes.results || [];
  const byId = new Map(rows.map((r) => [r.id, r]));
  const airInfo = new Map(); // capsuleId -> { lastAiredAt, lastAiredEndsAt }
  const future = [];
  const futureAtMap = new Map();
  let horizonEnd = now;

  for (const seg of segRes.results || []) {
    const startsAt = Number(seg.starts_at);
    const endsAt = Number(seg.ends_at);
    const payload = parsePayload(seg.payload) || {};
    const items = Array.isArray(payload.items) ? payload.items : [];
    const speech = items.filter((it) => it && it.kind === 'speech' && it.capsuleId);
    if (startsAt <= now) {
      for (const it of speech) {
        const prev = airInfo.get(it.capsuleId) || {};
        if (!prev.lastAiredAt || startsAt > prev.lastAiredAt) {
          prev.lastAiredAt = startsAt;
          prev.lastAiredEndsAt = endsAt;
        }
        airInfo.set(it.capsuleId, prev);
      }
    } else {
      if (endsAt > horizonEnd) horizonEnd = endsAt;
      for (const it of speech) {
        future.push({ it, startsAt, endsAt, slot: payload.slot || null, daypart: payload.daypart || null });
        if (!futureAtMap.has(it.capsuleId) || startsAt < futureAtMap.get(it.capsuleId)) {
          futureAtMap.set(it.capsuleId, startsAt);
        }
      }
    }
  }
  const scheduledIds = new Set(futureAtMap.keys());

  if (view === 'archive') {
    const periodParam = url.searchParams.get('period') || 'all';
    const periodSec = periodParam === '24' ? 86400 : periodParam === '72' ? 3 * 86400 : 0;
    const limitParam = url.searchParams.get('limit');
    const limitRaw = limitParam != null && limitParam !== '' ? Number(limitParam) : NaN;
    const limit = Number.isFinite(limitRaw) ? Math.max(1, Math.min(50, Math.floor(limitRaw))) : 20;
    const offsetParam = url.searchParams.get('offset');
    const offsetRaw = offsetParam != null && offsetParam !== '' ? Number(offsetParam) : 0;
    const offset = Number.isFinite(offsetRaw) ? Math.max(0, Math.floor(offsetRaw)) : 0;
    const filtered = [];
    for (const row of rows) {
      const base = capsuleViewFromRow(row);
      if (!matchesCapsuleFilters(base, kindFilter, q)) continue;
      const air = airInfo.get(row.id) || {};
      const airedAt = air.lastAiredAt || null;
      const live = Boolean(airedAt && air.lastAiredEndsAt && now >= airedAt && now < air.lastAiredEndsAt);
      const when = airedAt || base.createdAt;
      if (periodSec && when < now - periodSec) continue;
      const status = live
        ? 'live'
        : airedAt
          ? 'aired'
          : scheduledIds.has(row.id)
            ? 'queued'
            : base.active
              ? 'waiting'
              : 'archived';
      filtered.push({
        ...base,
        status,
        live,
        airedAt,
        futureAt: scheduledIds.has(row.id) ? futureAtMap.get(row.id) || null : null,
      });
    }
    const items = filtered.slice(offset, offset + limit);
    return json({
      ok: true,
      view,
      now,
      total: filtered.length,
      offset,
      limit,
      hasMore: offset + items.length < filtered.length,
      items,
    });
  }

  const scheduled = [];
  for (const f of future) {
    const row = byId.get(f.it.capsuleId);
    if (!row) continue;
    const base = capsuleViewFromRow(row);
    if (!matchesCapsuleFilters(base, kindFilter, q)) continue;
    scheduled.push({
      ...base,
      status: 'queued',
      startsAt: f.startsAt,
      endsAt: f.endsAt,
      estimatedAt: f.startsAt,
      slot: f.slot,
      slotLabel: f.slot ? slotLabel(f.slot) : 'Речь',
      daypart: f.daypart,
      daypartTitle: f.daypart ? DAYPARTS[f.daypart]?.title || null : null,
    });
  }

  // Весь активный запас капсул, не попавших в собранное расписание.
  const allWaiting = rows
    .filter((row) => Number(row.active) !== 0 && !scheduledIds.has(row.id))
    .map((row) => capsuleViewFromRow(row))
    .sort((a, b) => b.createdAt - a.createdAt || String(b.id).localeCompare(String(a.id)));
  let gridStart = Math.ceil(horizonEnd / SEGMENT_SEC) * SEGMENT_SEC;
  if (gridStart <= now) gridStart = (Math.floor(now / SEGMENT_SEC) + 1) * SEGMENT_SEC;
  const estimates = estimateWaitingSlots(allWaiting, gridStart, settings);
  const waiting = allWaiting
    .map((c, i) => ({
      ...c,
      status: 'waiting',
      position: i + 1,
      estimatedAt: estimates[i] || null,
    }))
    .filter((c) => matchesCapsuleFilters(c, kindFilter, q));

  return json({
    ok: true,
    view,
    now,
    scheduled,
    scheduledTotal: scheduled.length,
    waiting,
    waitingTotal: waiting.length,
    queueTotal: allWaiting.length,
    horizonEnd: horizonEnd > now ? horizonEnd : null,
  });
}

const VOICE_PREVIEW_VOICES = [
  'ru-RU-DmitryNeural',
  'en-US-AvaMultilingualNeural',
  'ru-RU-SvetlanaNeural',
  'en-US-AndrewMultilingualNeural',
];
const PREVIEW_ID_RE = /^pv_[a-z0-9]{8,24}$/;
const PREVIEW_TTL_SEC = 3600;
const PREVIEW_MAX_CHARS = 600;
const PREVIEW_MAX_TURNS = 6;

function normalizeVoiceAdjust(value, unit, fallback) {
  const s = String(value ?? '').trim().replace(/\s+/g, '');
  if (!s) return fallback;
  const m = /^([+-]?\d{1,2})(%|Hz)?$/i.exec(s);
  if (!m) return null;
  const suffix = m[2] || unit;
  if (suffix.toLowerCase() !== unit.toLowerCase()) return null;
  const n = Number(m[1]);
  if (!Number.isFinite(n) || Math.abs(n) > 30) return null;
  return `${n >= 0 ? '+' : '-'}${Math.abs(n)}${unit}`;
}

function buildVoicePreviewRequest(body) {
  const mode = body.mode === 'dialogue' ? 'dialogue' : body.mode === 'single' ? 'single' : null;
  if (!mode) throw new HttpError(400, 'invalid_request', 'mode должен быть single или dialogue');
  const voiceA = cleanString(body.voiceA, 60) || VOICE_PREVIEW_VOICES[0];
  const voiceB = cleanString(body.voiceB, 60) || VOICE_PREVIEW_VOICES[1];
  if (!VOICE_PREVIEW_VOICES.includes(voiceA) || !VOICE_PREVIEW_VOICES.includes(voiceB)) {
    throw new HttpError(400, 'invalid_voice', 'Недопустимый голос для пробы');
  }
  const rate = normalizeVoiceAdjust(body.rate, '%', '-4%');
  if (rate === null) throw new HttpError(400, 'invalid_request', 'rate должен быть вида -4%');
  const pitch = normalizeVoiceAdjust(body.pitch, 'Hz', '-3Hz');
  if (pitch === null) throw new HttpError(400, 'invalid_request', 'pitch должен быть вида -3Hz');
  const raw = String(body.text ?? '').replace(/\r\n?/g, '\n').trim();
  if (!raw) throw new HttpError(400, 'invalid_request', 'Введите текст пробы');
  if (raw.length > 4000) throw new HttpError(400, 'invalid_request', 'Слишком длинный текст пробы');

  if (mode === 'single') {
    const text = raw.replace(/\s+/g, ' ').trim();
    if (text.length < 5) throw new HttpError(400, 'invalid_request', 'Текст пробы слишком короткий');
    if (text.length > PREVIEW_MAX_CHARS) {
      throw new HttpError(400, 'invalid_request', `Текст пробы длиннее ${PREVIEW_MAX_CHARS} знаков`);
    }
    return { mode, voiceA, voiceB, rate, pitch, payload: { text } };
  }

  const lines = raw
    .split('\n')
    .map((x) => x.trim())
    .filter(Boolean);
  if (lines.length < 2) throw new HttpError(400, 'invalid_request', 'Для диалога нужно минимум две строки: реплика A и реплика B');
  if (lines.length > PREVIEW_MAX_TURNS) {
    throw new HttpError(400, 'invalid_request', `Для диалога не больше ${PREVIEW_MAX_TURNS} реплик`);
  }
  const turns = [];
  const roles = new Set();
  let total = 0;
  lines.forEach((line, idx) => {
    let role = idx % 2 === 0 ? 'A' : 'B';
    let text = line;
    const m = /^([ABab])\s*[:—-]\s*(.+)$/.exec(line);
    if (m) {
      role = m[1].toUpperCase();
      text = m[2].trim();
    }
    text = text.replace(/\s+/g, ' ').trim();
    if (text.length < 2) throw new HttpError(400, 'invalid_request', `Реплика ${idx + 1} слишком короткая`);
    if (text.length > 300) throw new HttpError(400, 'invalid_request', `Реплика ${idx + 1} длиннее 300 знаков`);
    total += text.length;
    turns.push({ speaker: role, text });
    roles.add(role);
  });
  if (total > PREVIEW_MAX_CHARS) throw new HttpError(400, 'invalid_request', `Текст пробы длиннее ${PREVIEW_MAX_CHARS} знаков`);
  if (roles.size < 2) throw new HttpError(400, 'invalid_request', 'В диалоге должны быть реплики A и B');
  return { mode, voiceA, voiceB, rate, pitch, payload: { turns } };
}

async function handleAdminVoicePreview(request, env) {
  if (!env.CAPSULES) throw new HttpError(503, 'kv_unavailable', 'Хранилище проб не настроено');
  const body = await readJson(request, 16 * 1024);
  const req = buildVoicePreviewRequest(body);
  const id = randomId('pv_');
  const now = nowSec();
  const record = {
    id,
    status: 'queued',
    createdAt: now,
    mode: req.mode,
    voiceA: req.voiceA,
    voiceB: req.mode === 'dialogue' ? req.voiceB : null,
    rate: req.rate,
    pitch: req.pitch,
  };
  await env.CAPSULES.put(`preview:${id}`, JSON.stringify(record), { expirationTtl: PREVIEW_TTL_SEC });
  const result = await dispatchWorkflow(env, 'voice-preview.yml', {
    preview_id: id,
    mode: req.mode,
    payload: JSON.stringify(req.payload),
    voice_a: req.voiceA,
    voice_b: req.voiceB,
    rate: req.rate,
    pitch: req.pitch,
  });
  if (!result.ok) {
    try {
      await env.CAPSULES.delete(`preview:${id}`);
    } catch {
      // ignore cleanup failure
    }
    const msg = result.message || (result.skipped ? 'GitHub Actions не настроен' : 'GitHub отклонил запуск');
    throw new HttpError(result.skipped ? 503 : 502, 'dispatch_failed', `Не удалось запустить синтез пробы: ${msg}`);
  }
  return json({ ok: true, id, status: 'queued', record }, 202);
}

async function handleAdminVoicePreviewStatus(request, env, id) {
  if (!env.CAPSULES) throw new HttpError(503, 'kv_unavailable', 'Хранилище проб не настроено');
  let rec = null;
  try {
    rec = await env.CAPSULES.get(`preview:${id}`, 'json');
  } catch {
    rec = null;
  }
  if (!rec || typeof rec !== 'object') throw new HttpError(404, 'not_found', 'Проба не найдена или уже истекла');
  return json({
    ok: true,
    ...rec,
    id,
    audioUrl: rec.status === 'done' ? `/api/audio/preview/${id}.m4a` : null,
  });
}

function summaryOfSegmentRow(row) {
  const payload = parsePayload(row.payload) || {};
  const items = Array.isArray(payload.items) ? payload.items : [];
  const speech = items
    .filter((i) => i && i.kind === 'speech')
    .map((i) => ({ id: i.capsuleId, kind: i.capsuleKind, title: i.title, duration: i.duration }));
  return {
    id: row.id,
    startsAt: Number(row.starts_at),
    endsAt: Number(row.ends_at),
    kind: row.kind,
    daypart: payload.daypart || null,
    daypartTitle: DAYPARTS[payload.daypart]?.title || null,
    slot: payload.slot || 'music',
    slotLabel: slotLabel(payload.slot),
    speech,
    musicCount: items.filter((i) => i && i.kind === 'music').length,
    totalItems: items.length,
  };
}

async function handleAdminStatus(request, env) {
  const db = env.DB;
  const now = nowSec();

  const settings = await getSettings(db);
  const state = await buildNowResponse(db, env, now);

  let currentItemId = null;
  let currentItemIndex = -1;
  if (state.block && Array.isArray(state.block.items)) {
    const off = state.block.offsetSec;
    currentItemIndex = state.block.items.findIndex(
      (it) => off >= Number(it.startSec) && off < Number(it.startSec) + Number(it.duration),
    );
    if (currentItemIndex >= 0) currentItemId = state.block.items[currentItemIndex].id || null;
  }

  const recentRes = await db
    .prepare(
      `SELECT id, kind, title, text, rubric, voice, duration, link, sources, created_at, published_at
       FROM capsules WHERE active = 1 ORDER BY created_at DESC LIMIT 16`,
    )
    .all();
  const recentCapsules = (recentRes.results || []).map((c) => {
    let sources = [];
    try {
      sources = JSON.parse(c.sources || '[]');
    } catch {
      sources = [];
    }
    return {
      id: c.id,
      kind: c.kind,
      title: c.title,
      rubric: c.rubric || null,
      voice: c.voice || null,
      duration: Number(c.duration),
      link: c.link || null,
      sourcesCount: Array.isArray(sources) ? sources.length : 0,
      sources: Array.isArray(sources) ? sources : [],
      text: c.kind === 'analysis' ? String(c.text || '').slice(0, 4000) : undefined,
      createdAt: Number(c.created_at),
      publishedAt: c.published_at ? Number(c.published_at) : null,
    };
  });

  const countsRes = await db
    .prepare(
      `SELECT
         SUM(CASE WHEN kind = 'digest' THEN 1 ELSE 0 END) AS digests,
         SUM(CASE WHEN kind = 'main' THEN 1 ELSE 0 END) AS mains,
         SUM(CASE WHEN kind = 'analysis' THEN 1 ELSE 0 END) AS analyses,
         COUNT(*) AS total
       FROM capsules WHERE active = 1`,
    )
    .first();
  const seenRow = await db.prepare('SELECT COUNT(*) AS n FROM seen').first();

  const upcomingRes = await db
    .prepare(
      `SELECT id, starts_at, ends_at, kind, payload FROM segments
       WHERE kind = 'regular' AND starts_at > ? ORDER BY starts_at ASC LIMIT 8`,
    )
    .bind(now)
    .all();
  const upcoming = (upcomingRes.results || []).map(summaryOfSegmentRow);

  const futureRow = await db
    .prepare(`SELECT COUNT(*) AS n, MAX(ends_at) AS max_end FROM segments WHERE kind = 'regular' AND starts_at > ?`)
    .bind(now)
    .first();

  const eventsRes = await db
    .prepare('SELECT id, ts, source, level, message, data FROM events ORDER BY id DESC LIMIT 15')
    .all();
  const events = (eventsRes.results || []).map((e) => ({
    id: e.id,
    ts: Number(e.ts),
    source: e.source,
    level: e.level,
    message: e.message,
    data: e.data || null,
  }));

  let manifest = { tracks: [] };
  try {
    manifest = await getManifest(db, env, settings);
  } catch {
    manifest = { tracks: [] };
  }

  let lastDispatch = null;
  if (settings.last_dispatch) {
    try {
      lastDispatch = JSON.parse(settings.last_dispatch);
    } catch {
      lastDispatch = null;
    }
  }

  return json({
    ok: true,
    now,
    version: VERSION,
    settings: {
      enabled: settings.enabled === '1',
      mode: settings.mode === 'emergency' ? 'emergency' : 'live',
      startedAt: settings.started_at ? Number(settings.started_at) : null,
      analysis: {
        format: settings.analysis_format === 'monologue' ? 'monologue' : 'dialogue',
        frequency: ['hourly', 'twice', 'off'].includes(settings.analysis_frequency) ? settings.analysis_frequency : 'hourly',
        slots: analysisSlotsFor(settings),
      },
    },
    state: { ...state, currentItemId, currentItemIndex },
    queues: {
      capsules: {
        digest: Number(countsRes?.digests || 0),
        main: Number(countsRes?.mains || 0),
        analysis: Number(countsRes?.analyses || 0),
        total: Number(countsRes?.total || 0),
        seenCount: Number(seenRow?.n || 0),
        recent: recentCapsules,
      },
      upcoming,
      futureCount: Number(futureRow?.n || 0),
      lastSegmentEnd: futureRow?.max_end != null ? Number(futureRow.max_end) : null,
    },
    manifest: manifestSummary(manifest),
    events,
    config: {
      githubConfigured: Boolean(env.GITHUB_TOKEN && env.GITHUB_REPO),
      repo: env.GITHUB_REPO || null,
      assetsBase: assetsBase(env),
      version: VERSION,
    },
    lastDispatch,
  });
}

// ---------------------------------------------------------------------------
// Pipeline handlers
// ---------------------------------------------------------------------------

async function handlePipelineCheck(request, env) {
  const body = await readJson(request, 256 * 1024);
  const raw = Array.isArray(body.guids) ? body.guids : [];
  if (raw.length > 200) throw new HttpError(400, 'too_many_guids', 'Не больше 200 guid за запрос');
  const guids = [...new Set(raw.map((g) => String(g || '').trim()).filter((g) => g && g.length <= 500))];

  const seen = new Set();
  const db = env.DB;
  for (let i = 0; i < guids.length; i += 40) {
    const chunk = guids.slice(i, i + 40);
    const placeholders = chunk.map(() => '?').join(',');
    const res = await db
      .prepare(`SELECT guid FROM seen WHERE guid IN (${placeholders})`)
      .bind(...chunk)
      .all();
    for (const row of res.results || []) seen.add(row.guid);
  }

  // Recent capsules help the pipeline avoid rebuilding an identical digest and
  // let it inspect what is already on air. Tokens never appear in this payload.
  const recentRes = await db
    .prepare(
      `SELECT id, kind, title, sources, created_at
       FROM capsules WHERE active = 1 ORDER BY created_at DESC LIMIT 40`,
    )
    .all();
  const recent = (recentRes.results || []).map((row) => {
    let guids = [];
    let sources = [];
    try {
      const parsed = JSON.parse(row.sources || '[]');
      if (Array.isArray(parsed)) {
        sources = parsed
          .filter((s) => s && typeof s === 'object')
          .map((s) => ({ guid: s.guid ? String(s.guid) : '', title: s.title ? String(s.title) : '', link: s.link || null }));
        guids = sources.map((s) => s.guid).filter(Boolean);
      }
    } catch {
      guids = [];
      sources = [];
    }
    return {
      id: row.id,
      kind: row.kind,
      title: row.title,
      sourceGuids: guids,
      sources,
      createdAt: Number(row.created_at),
    };
  });
  const settings = await getSettings(db);
  return json({
    ok: true,
    new: guids.filter((g) => !seen.has(g)),
    seenCount: seen.size,
    recent,
    recentAnalysis: recent.filter((c) => c.kind === 'analysis').slice(0, 16),
    config: {
      analysis: {
        format: settings.analysis_format === 'monologue' ? 'monologue' : 'dialogue',
        frequency: ['hourly', 'twice', 'off'].includes(settings.analysis_frequency)
          ? settings.analysis_frequency
          : 'hourly',
        slots: analysisSlotsFor(settings),
      },
    },
  });
}

function cleanString(value, maxLen) {
  if (value == null) return '';
  return String(value).replace(/\s+/g, ' ').trim().slice(0, maxLen);
}

function cleanMultiline(value, maxLen) {
  if (value == null) return '';
  const lines = String(value)
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map((line) => line.replace(/\s+/g, ' ').trim());
  return lines.join('\n').replace(/\n{3,}/g, '\n\n').trim().slice(0, maxLen);
}

function safeHttpUrl(value) {
  if (typeof value !== 'string' || !value.trim()) return null;
  try {
    const u = new URL(value.trim());
    if (u.protocol === 'http:' || u.protocol === 'https:') return u.toString().slice(0, 500);
  } catch {
    // ignore
  }
  return null;
}

function decodeAudioBase64(input, { minBytes = 8000, maxBytes = 1_800_000, label = 'капсулы' } = {}) {
  if (typeof input !== 'string') throw new HttpError(400, 'invalid_audio', `Не передано аудио ${label}`);
  const clean = input.replace(/^data:audio\/[a-z0-9.+-]+;base64,/i, '').replace(/\s+/g, '');
  const maxBase64 = Math.ceil(maxBytes / 3) * 4 + 1024;
  if (clean.length < 200 || clean.length > maxBase64) {
    throw new HttpError(400, 'invalid_audio', `Некорректный размер аудио ${label}`);
  }
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(clean)) {
    throw new HttpError(400, 'invalid_audio', 'Аудио не является корректным base64');
  }
  let bin;
  try {
    bin = atob(clean);
  } catch {
    throw new HttpError(400, 'invalid_audio', 'Не удалось декодировать base64');
  }
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  if (bytes.byteLength < minBytes || bytes.byteLength > maxBytes) {
    throw new HttpError(400, 'invalid_audio', 'Размер аудио вне допустимых пределов');
  }
  // MP4/M4A has 'ftyp' at bytes 4..8; raw AAC ADTS starts with 0xFFF sync word.
  const isM4a =
    bytes[4] === 0x66 && bytes[5] === 0x74 && bytes[6] === 0x79 && bytes[7] === 0x70;
  const isAdts = bytes[0] === 0xff && (bytes[1] & 0xf0) === 0xf0;
  if (!isM4a && !isAdts) {
    throw new HttpError(400, 'invalid_audio', 'Ожидался AAC/M4A-файл');
  }
  return bytes;
}

function decodeBase64Audio(input) {
  return decodeAudioBase64(input);
}

function decodeMusicBase64(input) {
  return decodeAudioBase64(input, { minBytes: 50_000, maxBytes: 8_000_000, label: 'трека' });
}

const CAPSULE_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$/;

async function handlePipelineIngest(request, env) {
  const body = await readJson(request, 14 * 1024 * 1024);
  const list = Array.isArray(body.capsules) ? body.capsules : [];
  if (!list.length || list.length > SEGMENT_LIMIT_INGEST) {
    throw new HttpError(400, 'invalid_request', `Передайте от 1 до ${SEGMENT_LIMIT_INGEST} капсул в capsules`);
  }
  if (!env.CAPSULES) throw new HttpError(503, 'kv_unavailable', 'KV для капсул не настроен');

  const now = nowSec();
  const db = env.DB;
  const prepared = [];
  const stored = [];

  for (const c of list) {
    if (!c || typeof c !== 'object') throw new HttpError(400, 'invalid_capsule', 'Некорректная капсула');
    const kind = c.kind === 'digest' ? 'digest' : c.kind === 'main' ? 'main' : c.kind === 'analysis' ? 'analysis' : null;
    if (!kind) throw new HttpError(400, 'invalid_capsule', 'kind должен быть digest, main или analysis');
    const title = cleanString(c.title, 240);
    const text = cleanMultiline(c.text, 6000);
    if (!title || text.length < 10) throw new HttpError(400, 'invalid_capsule', 'Нужны title и text капсулы');
    const duration = Number(c.duration);
    if (!Number.isFinite(duration) || duration < 10 || duration > 180) {
      throw new HttpError(400, 'invalid_capsule', 'duration капсулы должна быть от 10 до 180 секунд');
    }
    const bytes = decodeBase64Audio(c.audioBase64);
    const id = CAPSULE_ID_RE.test(String(c.id || '')) ? String(c.id) : `cap_${kind}_${randomId()}`;
    const rubric = cleanString(c.rubric, 60) || null;
    // Голос диалога edge-tts длиннее 40 знаков: "edge:ru-RU-...+edge:en-US-...".
    const voice = cleanString(c.voice, 120) || null;
    const link = safeHttpUrl(c.link);
    const publishedAt = Number.isFinite(Number(c.publishedAt)) && Number(c.publishedAt) > 0 ? Math.floor(Number(c.publishedAt)) : now;

    const sources = [];
    const rawSources = Array.isArray(c.sources) ? c.sources.slice(0, 12) : [];
    for (const s of rawSources) {
      if (!s || typeof s !== 'object') continue;
      const guid = cleanString(s.guid, 500);
      if (!guid) continue;
      sources.push({ guid, title: cleanString(s.title, 300), link: safeHttpUrl(s.link) });
    }

    prepared.push({ id, kind, title, text, rubric, voice, duration: Math.round(duration * 1000) / 1000, link, publishedAt, sources, bytes });
  }

  // Store audio bytes in KV first, then metadata in D1.
  for (const p of prepared) {
    await env.CAPSULES.put(`capsule:${p.id}`, p.bytes, {
      metadata: { contentType: 'audio/mp4', kind: p.kind, duration: p.duration },
    });
  }

  const stmts = [];
  for (const p of prepared) {
    stmts.push(
      db
        .prepare(
          `INSERT INTO capsules
             (id, kind, title, text, rubric, voice, duration, audio_key, link, sources, created_at, published_at, active)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
           ON CONFLICT(id) DO UPDATE SET
             kind = excluded.kind, title = excluded.title, text = excluded.text,
             rubric = excluded.rubric, voice = excluded.voice, duration = excluded.duration,
             audio_key = excluded.audio_key, link = excluded.link, sources = excluded.sources,
             published_at = excluded.published_at, active = 1`,
        )
        .bind(
          p.id,
          p.kind,
          p.title,
          p.text,
          p.rubric,
          p.voice,
          p.duration,
          `capsule:${p.id}`,
          p.link,
          JSON.stringify(p.sources),
          now,
          p.publishedAt,
        ),
    );
    // Analysis capsules reuse already-published articles and must never mark them
    // as processed for the news pipeline.
    if (p.kind !== 'analysis') {
      for (const s of p.sources) {
        stmts.push(
          db
            .prepare(
              `INSERT INTO seen (guid, first_seen, title, link, kind, capsule_id)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(guid) DO UPDATE SET
                 kind = excluded.kind, capsule_id = excluded.capsule_id,
                 title = COALESCE(excluded.title, seen.title), link = COALESCE(excluded.link, seen.link)`,
            )
            .bind(s.guid, now, s.title || null, s.link || null, p.kind, p.id),
        );
      }
    }
    stored.push({ id: p.id, kind: p.kind, duration: p.duration, bytes: p.bytes.byteLength, title: p.title });
  }
  for (let i = 0; i < stmts.length; i += 40) {
    await db.batch(stmts.slice(i, i + 40));
  }

  await logEvent(
    db,
    {
      source: 'pipeline',
      level: 'info',
      message: `Получены капсулы: ${stored.map((s) => `${s.kind} «${s.title.slice(0, 60)}»`).join('; ')}`,
      data: { stored: stored.map((s) => ({ id: s.id, kind: s.kind, duration: s.duration, bytes: s.bytes })) },
    },
    now,
  );

  return json({ ok: true, stored });
}

/**
 * Server-side fetch of a tochka.by article page for pipelines running on GitHub
 * runners (tochka.by answers datacenter IPs with an anti-bot "Verification" page).
 * Strict allowlist: only https://tochka.by/articles/... ; requires PIPELINE_TOKEN.
 */
async function handlePipelineArticle(request, env) {
  const body = await readJson(request, 16 * 1024);
  let target;
  try {
    target = new URL(String(body.url || '').trim());
  } catch {
    throw new HttpError(400, 'invalid_url', 'Некорректный URL статьи');
  }
  if (target.protocol !== 'https:' || target.hostname.toLowerCase() !== 'tochka.by' || !target.pathname.startsWith('/articles/')) {
    throw new HttpError(400, 'invalid_url', 'Разрешены только https://tochka.by/articles/...');
  }
  let res;
  try {
    res = await fetch(target.toString(), {
      method: 'GET',
      headers: {
        Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'ru-RU,ru;q=0.9,en;q=0.5',
        'User-Agent':
          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
      },
      cf: { cacheTtl: 300, cacheEverything: true },
      signal: AbortSignal.timeout(20000),
    });
  } catch (err) {
    return errorJson(502, 'upstream_error', `Не удалось загрузить статью: ${String(err?.message || err).slice(0, 160)}`);
  }
  const raw = await res.text();
  const html = raw.slice(0, 700000);
  return json({
    ok: res.ok,
    status: res.status,
    url: target.toString(),
    bytes: raw.length,
    html,
  });
}

const DEFAULT_WORKERS_AI_MODEL = '@cf/meta/llama-3.3-70b-instruct-fp8-fast';

/** LLM-прокси через бесплатный Workers AI binding (для «Разбора» из GitHub Actions). */
async function handlePipelineLlm(request, env) {
  if (!env.AI || typeof env.AI.run !== 'function') {
    throw new HttpError(503, 'ai_unavailable', 'Binding Workers AI не настроен в Worker');
  }
  const body = await readJson(request, 256 * 1024);
  const system = cleanString(body.system, 12000);
  const user = cleanString(body.user, 32000);
  if (!user) throw new HttpError(400, 'invalid_request', 'Нужно поле user');
  const model = cleanString(body.model, 120) || DEFAULT_WORKERS_AI_MODEL;
  let result;
  try {
    result = await env.AI.run(model, {
      messages: [
        ...(system ? [{ role: 'system', content: system }] : []),
        { role: 'user', content: user },
      ],
      temperature: 0.35,
      max_tokens: 1400,
    });
  } catch (err) {
    console.error('workers ai failed', err && err.message ? err.message : err);
    return errorJson(502, 'llm_upstream_error', `Workers AI: ${String(err?.message || err).slice(0, 200)}`);
  }
  let content = '';
  if (typeof result === 'string') content = result;
  else if (result && typeof result.response === 'string') content = result.response;
  else if (result && result.choices && result.choices[0] && result.choices[0].message) {
    content = String(result.choices[0].message.content || '');
  } else if (result && result.result && typeof result.result.response === 'string') {
    content = result.result.response;
  }
  if (!content.trim()) {
    return errorJson(502, 'llm_empty', 'Workers AI вернул пустой ответ');
  }
  return json({ ok: true, content: content.trim(), model });
}

async function handlePipelineRebuild(request, env) {
  const body = await readJson(request, 16 * 1024);
  const now = nowSec();
  const horizonSec = Number.isFinite(Number(body.horizonHours))
    ? Math.max(1, Math.min(36, Number(body.horizonHours))) * 3600
    : 24 * 3600;
  const rebuild = await rebuildSchedule(env.DB, env, { now, horizonSec, source: 'pipeline-rebuild' });
  return json({ ok: true, rebuild });
}

async function handlePipelineMusic(request, env) {
  const body = await readJson(request, 2 * 1024 * 1024);
  const rawManifest = body.manifest && typeof body.manifest === 'object' ? body.manifest : body;
  if (!rawManifest || !Array.isArray(rawManifest.tracks)) {
    throw new HttpError(400, 'invalid_manifest', 'Ожидался manifest с массивом tracks');
  }
  if (rawManifest.tracks.length > 1000) {
    throw new HttpError(400, 'invalid_manifest', 'Слишком много треков в manifest');
  }
  const normalized = await storeManifest(env.DB, rawManifest);
  const now = nowSec();
  const settings = await getSettings(env.DB);
  await logEvent(
    env.DB,
    {
      source: 'music',
      level: 'info',
      message: `Музыкальная библиотека обновлена: ${normalized.tracks.length} треков`,
      data: manifestSummary(normalized),
    },
    now,
  );
  let rebuild = null;
  if (settings.enabled === '1') {
    try {
      rebuild = await rebuildSchedule(env.DB, env, { now, source: 'pipeline-music' });
    } catch (err) {
      rebuild = { error: String(err?.message || err).slice(0, 240) };
    }
  }
  return json({ ok: true, manifest: manifestSummary(normalized), rebuild });
}

const MUSIC_KV_PREFIX = 'music:';

async function handlePipelineMusicCheck(request, env) {
  if (!env.CAPSULES) throw new HttpError(503, 'kv_unavailable', 'Хранилище аудио не настроено');
  const tracks = [];
  let cursor;
  do {
    const res = await env.CAPSULES.list({ prefix: MUSIC_KV_PREFIX, cursor, limit: 1000 });
    for (const k of res.keys || []) {
      const name = String(k.name || '');
      if (!name.startsWith(MUSIC_KV_PREFIX)) continue;
      const meta = k.metadata || {};
      const size = Number(meta.size);
      const duration = Number(meta.duration);
      tracks.push({
        id: name.slice(MUSIC_KV_PREFIX.length),
        size: Number.isFinite(size) && size > 0 ? size : null,
        duration: Number.isFinite(duration) && duration > 0 ? duration : null,
      });
    }
    cursor = res.list_complete ? null : res.cursor;
  } while (cursor);
  return json({ ok: true, tracks });
}

async function handlePipelineMusicUpload(request, env) {
  if (!env.CAPSULES) throw new HttpError(503, 'kv_unavailable', 'Хранилище аудио не настроено');
  const body = await readJson(request, 16 * 1024 * 1024);
  const id = cleanString(body.id, 90);
  if (!CAPSULE_ID_RE.test(id)) throw new HttpError(400, 'invalid_request', 'Некорректный id трека');
  const file = cleanString(body.file, 140) || `${id}.m4a`;
  const bytes = decodeMusicBase64(body.audioBase64);
  const durationRaw = Number(body.duration);
  const duration = Number.isFinite(durationRaw) && durationRaw > 0 ? Math.round(durationRaw * 1000) / 1000 : null;
  await env.CAPSULES.put(`${MUSIC_KV_PREFIX}${id}`, bytes, {
    metadata: { contentType: 'audio/mp4', size: bytes.byteLength, duration },
  });
  const now = nowSec();
  await logEvent(
    env.DB,
    {
      source: 'music',
      level: 'info',
      message: `Аудио трека загружено в KV: ${id} (${bytes.byteLength} байт)`,
      data: { id, file, bytes: bytes.byteLength, duration },
    },
    now,
  );
  return json({ ok: true, id, file, bytes: bytes.byteLength, duration });
}

async function handlePipelineVoicePreview(request, env) {
  if (!env.CAPSULES) throw new HttpError(503, 'kv_unavailable', 'Хранилище проб не настроено');
  const body = await readJson(request, 6 * 1024 * 1024);
  const id = String(body.id || '').trim();
  if (!PREVIEW_ID_RE.test(id)) throw new HttpError(400, 'invalid_request', 'Некорректный id пробы');
  const status = body.status === 'done' ? 'done' : body.status === 'error' ? 'error' : null;
  if (!status) throw new HttpError(400, 'invalid_request', 'status должен быть done или error');
  const now = nowSec();
  let rec = null;
  try {
    rec = await env.CAPSULES.get(`preview:${id}`, 'json');
  } catch {
    rec = null;
  }
  const base = rec && typeof rec === 'object' ? rec : { id, createdAt: now };

  if (status === 'error') {
    const update = {
      ...base,
      id,
      status: 'error',
      message: cleanString(body.message, 300) || 'Не удалось синтезировать пробу',
      completedAt: now,
    };
    await env.CAPSULES.put(`preview:${id}`, JSON.stringify(update), { expirationTtl: PREVIEW_TTL_SEC });
    return json({ ok: true, id, status: 'error' });
  }

  const bytes = decodeAudioBase64(body.audioBase64, { minBytes: 1200, maxBytes: 2_500_000, label: 'пробы' });
  const durationRaw = Number(body.duration);
  const duration = Number.isFinite(durationRaw) && durationRaw > 0 ? Math.round(durationRaw * 1000) / 1000 : null;
  await env.CAPSULES.put(`preview:${id}:audio`, bytes, {
    metadata: { contentType: 'audio/mp4', duration },
    expirationTtl: PREVIEW_TTL_SEC,
  });
  const update = {
    ...base,
    id,
    status: 'done',
    completedAt: now,
    duration,
    voice: cleanString(body.voice, 120) || null,
    engine: cleanString(body.engine, 20) || null,
    mode: body.mode === 'dialogue' ? 'dialogue' : base.mode || 'single',
    rate: normalizeVoiceAdjust(body.rate, '%', base.rate || '-4%') || base.rate || null,
    pitch: normalizeVoiceAdjust(body.pitch, 'Hz', base.pitch || '-3Hz') || base.pitch || null,
    message: null,
  };
  await env.CAPSULES.put(`preview:${id}`, JSON.stringify(update), { expirationTtl: PREVIEW_TTL_SEC });
  return json({ ok: true, id, status: 'done', duration });
}

async function handlePipelineReport(request, env) {
  const body = await readJson(request, 256 * 1024);
  const source = ['news', 'music', 'analysis', 'pipeline', 'rss'].includes(String(body.source))
    ? String(body.source)
    : 'pipeline';
  const level = ['info', 'warn', 'error'].includes(String(body.level)) ? String(body.level) : 'info';
  const message = cleanString(body.message, 400);
  if (!message) throw new HttpError(400, 'invalid_report', 'Нужно поле message');
  const now = nowSec();
  await logEvent(env.DB, { source, level, message, data: body.data ?? null }, now);
  return json({ ok: true });
}
