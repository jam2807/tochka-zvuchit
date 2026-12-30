// D1/KV access and broadcast state assembly.

import {
  DAYPARTS,
  SEGMENT_SEC,
  daypartFor,
  isValidDaypart,
  round3,
  segmentStartSec,
  slotLabel,
} from './time.js';
import {
  DEFAULT_HORIZON_SEC,
  capsuleAudioUrl,
  emptyManifest,
  normalizeManifest,
} from './manifest.js';
import {
  buildLaunchSegment,
  buildMusicOnlyPayload,
  parsePayload,
  planSchedule,
} from './schedule.js';

export const DEFAULT_ASSETS_BASE = 'https://tochka-zvuchit.jam85.workers.dev';
export const CAPSULE_TTL_SEC = 7 * 86400;
export const HISTORY_WINDOW_SEC = 72 * 3600;
// Never retire the last fresh capsules of each kind: even during a quiet news day
// every ten-minute block must be able to open with speech.
export const MIN_ACTIVE_CAPSULES_PER_KIND = 8;
export const STATION = {
  name: 'Точка Звучит',
  tagline: 'Портал, который звучит',
  brand: '#0033EF',
  portal: 'tochka.by',
};

export function assetsBase(env) {
  return String(env?.ASSETS_BASE || DEFAULT_ASSETS_BASE).replace(/\/+$/, '');
}

export async function getSettings(db) {
  const res = await db.prepare('SELECT key, value FROM settings').all();
  const map = {};
  for (const row of res.results || []) map[row.key] = row.value;
  return map;
}

export function settingsBatch(db, entries, now) {
  const stmts = entries.map(([key, value]) =>
    db
      .prepare(
        `INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
         ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at`,
      )
      .bind(String(key), String(value), now),
  );
  return stmts;
}

export async function setSettings(db, entries, now) {
  if (!entries.length) return;
  await db.batch(settingsBatch(db, entries, now));
}

export async function setSetting(db, key, value, now) {
  await setSettings(db, [[key, value]], now);
}

export async function logEvent(db, { source = 'system', level = 'info', message = '', data = null }, now) {
  const safeSource = String(source).slice(0, 32);
  const safeLevel = ['info', 'warn', 'error'].includes(level) ? level : 'info';
  const safeMessage = String(message).replace(/\s+/g, ' ').trim().slice(0, 400);
  let dataStr = null;
  if (data != null) {
    try {
      dataStr = JSON.stringify(data).slice(0, 6000);
    } catch {
      dataStr = null;
    }
  }
  await db
    .prepare('INSERT INTO events (ts, source, level, message, data) VALUES (?, ?, ?, ?, ?)')
    .bind(now, safeSource, safeLevel, safeMessage, dataStr)
    .run();
  // Keep the log bounded; extra write is cheap and only happens on state changes.
  await db.prepare('DELETE FROM events WHERE ts < ?').bind(now - 7 * 86400).run();
}

/** Normalized music manifest: D1 copy first, then the bundled static manifest asset. */
export async function getManifest(db, env, settings = null) {
  const s = settings || (await getSettings(db));
  let manifest = emptyManifest();
  if (s.music_manifest) {
    try {
      manifest = normalizeManifest(JSON.parse(s.music_manifest));
    } catch {
      manifest = emptyManifest();
    }
  }
  if (!manifest.tracks.length) {
    const base = assetsBase(env);
    if (base) {
      try {
        // In production the static manifest is read through the ASSETS binding
        // (no network round-trip). Tests and local mocks fall back to fetch().
        const res =
          env.ASSETS && typeof env.ASSETS.fetch === 'function'
            ? await env.ASSETS.fetch(
                new Request(`${base}/music/manifest.json`, { headers: { Accept: 'application/json' } }),
              )
            : await fetch(`${base}/music/manifest.json`, {
                headers: { Accept: 'application/json' },
                cf: { cacheTtl: 300, cacheEverything: true },
              });
        if (res.ok) {
          const fetched = normalizeManifest(await res.json());
          if (fetched.tracks.length) {
            manifest = fetched;
            try {
              await setSetting(db, 'music_manifest', JSON.stringify(fetched), Math.floor(Date.now() / 1000));
            } catch {
              // best-effort cache only
            }
          }
        }
      } catch {
        // no static manifest available — fallback loop still prevents silence
      }
    }
  }
  return manifest;
}

export async function storeManifest(db, rawManifest) {
  const normalized = normalizeManifest(rawManifest);
  const now = Math.floor(Date.now() / 1000);
  const payload = {
    version: 1,
    updatedAt: normalized.updatedAt || new Date(now * 1000).toISOString(),
    tracks: normalized.tracks,
  };
  await setSetting(db, 'music_manifest', JSON.stringify(payload), now);
  return normalizeManifest(payload);
}

export async function listCapsulesForSchedule(db, limit = 200) {
  const res = await db
    .prepare(
      `SELECT id, kind, title, duration, rubric, link, created_at, active
       FROM capsules WHERE active = 1 ORDER BY created_at DESC LIMIT ?`,
    )
    .bind(limit)
    .all();
  return res.results || [];
}

/**
 * Rebuild future regular segments. The already-started current segment is never
 * overwritten; if it is missing (e.g. fresh install) it is created from "now".
 */
/**
 * Deactivate capsules older than CAPSULE_TTL_SEC while keeping at least
 * MIN_ACTIVE_CAPSULES_PER_KIND newest capsules of every speech kind active.
 */
async function pruneCapsules(db, now) {
  const cutoff = now - CAPSULE_TTL_SEC;
  const res = await db
    .prepare(
      `SELECT id, kind FROM capsules
       WHERE active = 1 AND created_at < ?
       ORDER BY kind ASC, created_at DESC, id DESC`,
    )
    .bind(cutoff)
    .all();
  const kept = new Map();
  const toDisable = [];
  for (const row of res.results || []) {
    const kind = String(row.kind || 'main');
    const count = kept.get(kind) || 0;
    if (count < MIN_ACTIVE_CAPSULES_PER_KIND) {
      kept.set(kind, count + 1);
    } else {
      toDisable.push(row.id);
    }
  }
  for (let i = 0; i < toDisable.length; i += 50) {
    const chunk = toDisable.slice(i, i + 50);
    const stmts = chunk.map((id) => db.prepare('UPDATE capsules SET active = 0 WHERE id = ?').bind(id));
    await db.batch(stmts);
  }
}

export async function rebuildSchedule(db, env, { now, horizonSec = DEFAULT_HORIZON_SEC, source = 'admin' } = {}) {
  const t = Math.floor(now ?? Date.now() / 1000);
  const base = assetsBase(env);
  const settings = await getSettings(db);
  // Capsules older than 7 days are retired, keeping a small archive per kind so
  // the schedule never runs out of news even when the feed is quiet.
  await pruneCapsules(db, t);
  const manifest = await getManifest(db, env, settings);
  const capsules = await listCapsulesForSchedule(db, 500);
  const curStart = segmentStartSec(t);

  const recentRes = await db
    .prepare(
      `SELECT id, starts_at, ends_at, kind, payload
       FROM segments
       WHERE kind = 'regular' AND starts_at >= ? AND starts_at <= ?
       ORDER BY starts_at ASC`,
    )
    .bind(t - HISTORY_WINDOW_SEC, t)
    .all();
  const recentRows = recentRes.results || [];
  const currentExists = recentRows.some((r) => Number(r.starts_at) === curStart && Number(r.ends_at) > t);

  const plan = planSchedule({
    now: t,
    horizonSec: Math.max(SEGMENT_SEC, Math.min(horizonSec, 36 * 3600)),
    recentRows,
    currentExists,
    capsules,
    manifest,
    assetsBase: base,
    settings,
  });

  const builtAt = t;
  const builtBy = String(source).slice(0, 40);
  const stmts = [];
  for (const row of plan.rows) {
    stmts.push(
      db
        .prepare(
          `INSERT INTO segments (id, starts_at, ends_at, kind, payload, built_at, built_by)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
             starts_at = excluded.starts_at,
             ends_at = excluded.ends_at,
             kind = excluded.kind,
             payload = excluded.payload,
             built_at = excluded.built_at,
             built_by = excluded.built_by`,
        )
        .bind(
          row.id,
          row.startsAt,
          row.endsAt,
          row.kind,
          JSON.stringify(row.payload),
          builtAt,
          builtBy,
        ),
    );
  }
  // Keep 72 hours of aired segments: they drive capsule and music rotation history.
  stmts.push(db.prepare('DELETE FROM segments WHERE ends_at < ?').bind(t - HISTORY_WINDOW_SEC));

  for (let i = 0; i < stmts.length; i += 40) {
    await db.batch(stmts.slice(i, i + 40));
  }

  const summary = {
    built: plan.rows.length,
    currentIncluded: !currentExists,
    keptCurrent: currentExists,
    horizonHours: Math.round((Math.max(SEGMENT_SEC, Math.min(horizonSec, 36 * 3600)) / 3600) * 10) / 10,
    firstStart: plan.rows[0]?.startsAt ?? null,
    lastEnd: plan.rows.length ? plan.rows[plan.rows.length - 1].endsAt : null,
    capsulesAvailable: capsules.length,
    musicTracks: manifest.tracks.length,
    analysisSlots: plan.analysisSlots,
    analysisFrequency: settings.analysis_frequency || 'hourly',
    analysisFormat: settings.analysis_format || 'dialogue',
  };

  await logEvent(
    db,
    {
      source,
      level: 'info',
      message: `Расписание пересобрано: ${summary.built} сегментов, капсул ${capsules.length}, треков ${manifest.tracks.length}`,
      data: summary,
    },
    t,
  );
  return summary;
}

export async function insertLaunchSegment(db, env, now) {
  const row = buildLaunchSegment({ startSec: now, assetsBase: assetsBase(env) });
  await db
    .prepare(
      `INSERT INTO segments (id, starts_at, ends_at, kind, payload, built_at, built_by)
       VALUES (?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(id) DO UPDATE SET
         starts_at = excluded.starts_at, ends_at = excluded.ends_at,
         payload = excluded.payload, built_at = excluded.built_at, built_by = excluded.built_by`,
    )
    .bind(row.id, row.startsAt, row.endsAt, row.kind, JSON.stringify(row.payload), now, 'admin-start')
    .run();
  return row;
}

export function materializeBlock(now, row, payload, opts = {}) {
  const startsAt = Number(row.starts_at);
  const endsAt = Number(row.ends_at);
  const durationSec = round3(endsAt - startsAt);
  const offsetSec = round3(Math.max(0, Math.min(now - startsAt, Math.max(0, durationSec - 0.001))));
  const items = Array.isArray(payload?.items) ? payload.items : [];
  const daypart = isValidDaypart(payload?.daypart) ? payload.daypart : daypartFor(now);
  const meta = DAYPARTS[daypart] || DAYPARTS.day;
  return {
    id: row.id,
    kind: row.kind || 'regular',
    startsAt,
    endsAt,
    durationSec,
    offsetSec,
    daypart,
    daypartTitle: meta.title,
    daypartShort: meta.short,
    slot: payload?.slot || 'music',
    slotLabel: slotLabel(payload?.slot),
    fallback: Boolean(opts.fallback),
    emergency: Boolean(opts.emergency),
    launch: Boolean(opts.launch),
    items,
  };
}

function liveResponse(now, mode, row, payload, opts = {}) {
  return {
    now,
    live: true,
    mode,
    station: STATION,
    block: materializeBlock(now, row, payload, opts),
  };
}

/**
 * Assemble the public /api/now response. Never throws on missing schedule rows:
 * a static fallback music block is served instead of silence.
 */
export async function buildNowResponse(db, env, now = Math.floor(Date.now() / 1000)) {
  const t = Math.floor(now);
  const settings = await getSettings(db);
  if (settings.enabled !== '1') {
    return {
      now: t,
      live: false,
      mode: 'off',
      station: STATION,
      block: null,
      message: settings.stopped_message || 'Эфир скоро вернётся',
    };
  }
  const mode = settings.mode === 'emergency' ? 'emergency' : 'live';
  const base = assetsBase(env);

  if (mode === 'live') {
    const launch = await db
      .prepare(
        `SELECT id, starts_at, ends_at, kind, payload FROM segments
         WHERE kind = 'launch' AND starts_at <= ? AND ends_at > ?
         ORDER BY starts_at DESC LIMIT 1`,
      )
      .bind(t, t)
      .first();
    if (launch) {
      const payload = parsePayload(launch.payload);
      if (payload && Array.isArray(payload.items) && payload.items.length) {
        return liveResponse(t, 'live', launch, payload, { launch: true });
      }
    }
  }

  const curStart = segmentStartSec(t);

  if (mode === 'emergency') {
    const manifest = await getManifest(db, env, settings);
    const payload = buildMusicOnlyPayload({ startSec: curStart, manifest, assetsBase: base, seedKey: 'emergency' });
    const row = { id: `emergency_${curStart}`, kind: 'emergency', starts_at: curStart, ends_at: curStart + SEGMENT_SEC };
    return liveResponse(t, 'emergency', row, payload, { emergency: true });
  }

  const regular = await db
    .prepare(
      `SELECT id, starts_at, ends_at, kind, payload FROM segments
       WHERE kind = 'regular' AND starts_at <= ? AND ends_at > ?
       ORDER BY starts_at DESC LIMIT 1`,
    )
    .bind(t, t)
    .first();
  if (regular) {
    const payload = parsePayload(regular.payload);
    if (payload && Array.isArray(payload.items) && payload.items.length) {
      return liveResponse(t, 'live', regular, payload);
    }
  }

  // No published regular segment for this ten-minute window: live music fallback.
  const manifest = await getManifest(db, env, settings);
  const payload = buildMusicOnlyPayload({ startSec: curStart, manifest, assetsBase: base, seedKey: 'fallback' });
  const row = { id: `fallback_${curStart}`, kind: 'fallback', starts_at: curStart, ends_at: curStart + SEGMENT_SEC };
  return liveResponse(t, 'live', row, payload, { fallback: true });
}

export function audioUrlForCapsule(id) {
  return capsuleAudioUrl(id);
}
