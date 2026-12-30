// Deterministic broadcast schedule builder.
// Every ten-minute segment is immutable once it has started. Future segments are
// rebuilt from the freshest capsules and music manifest, so news lands at the next
// ten-minute boundary while every listener still hears the same thing at the same time.

import {
  DAYPARTS,
  SEGMENT_SEC,
  analysisSlotsFor,
  daypartFor,
  round3,
  segmentStartSec,
  slotKindFor,
} from './time.js';
import {
  FALLBACK_LOOP_DURATION,
  LAUNCH_JINGLE_DURATION,
  LAUNCH_PAD_SEC,
  capsuleAudioUrl,
  fallbackLoopUrl,
  launchJingleUrl,
  musicTrackAudioUrl,
} from './manifest.js';

const SPEECH_KINDS = new Set(['digest', 'main', 'analysis']);

/** Stable 32-bit FNV-1a hash. */
export function hashString(str) {
  let h = 0x811c9dc5;
  const s = String(str);
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h >>> 0;
}

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function seededShuffle(items, seed) {
  const arr = items.slice();
  const rnd = mulberry32(hashString(seed));
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(rnd() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

function safeHttpUrl(value) {
  if (typeof value !== 'string') return null;
  try {
    const u = new URL(value);
    if (u.protocol === 'http:' || u.protocol === 'https:') return u.toString();
  } catch {
    // ignore
  }
  return null;
}

/**
 * Stateful crossing-segment rotation deck. A rebuild reconstructs the current round
 * from the tracks that have already aired, so future segments never repeat a track
 * until the whole library has been played, regardless of ten-minute segment seeds.
 */
export function createMusicRotation(tracks, { seed = 'deck', history = [] } = {}) {
  const safeTracks = Array.isArray(tracks) ? tracks.filter((t) => t && t.id) : [];
  const known = new Set(safeTracks.map((t) => t.id));
  const played = new Set();
  let lastId = null;
  let lastArtist = null;
  for (const row of history || []) {
    const id = row && row.id ? String(row.id) : '';
    if (!id || !known.has(id)) continue;
    if (played.has(id)) played.clear(); // a repeated track starts a new round
    played.add(id);
    lastId = id;
    lastArtist = row.artist ? String(row.artist) : lastArtist;
  }
  if (played.size >= safeTracks.length && safeTracks.length > 1) played.clear();
  return {
    tracks: safeTracks,
    seed,
    round: 0,
    order: seededShuffle(safeTracks, `${seed}:0`),
    played,
    lastId,
    lastArtist,
  };
}

/**
 * Picks the next track from the shared rotation deck.
 * Within the next few deck positions it prefers the current daypart, but never
 * narrows the library to one daypart (soft preference).
 */
export function pickNextTrack(rotation, daypart) {
  if (!rotation || !rotation.tracks.length) return null;
  const total = rotation.tracks.length;
  for (let attempt = 0; attempt < 4; attempt++) {
    const look = rotation.order.slice(0, Math.min(24, rotation.order.length));
    const eligible = look.filter((t) => !rotation.played.has(t.id) && (t.id !== rotation.lastId || total === 1));
    if (eligible.length) {
      const strictArtist = eligible.find(
        (t) => t.daypart === daypart && !(rotation.lastArtist && t.artist && t.artist === rotation.lastArtist),
      );
      const byDaypart = eligible.find((t) => t.daypart === daypart);
      const pick = strictArtist || byDaypart || eligible.find((t) => !(rotation.lastArtist && t.artist && t.artist === rotation.lastArtist)) || eligible[0];
      rotation.order = rotation.order.filter((t) => t.id !== pick.id);
      rotation.played.add(pick.id);
      rotation.lastId = pick.id;
      if (pick.artist) rotation.lastArtist = pick.artist;
      return pick;
    }
    const remaining = rotation.order.filter((t) => !rotation.played.has(t.id) && (t.id !== rotation.lastId || total === 1));
    if (remaining.length) {
      rotation.order = remaining;
      continue;
    }
    // Whole library has played: start a new round with a fresh deterministic shuffle.
    rotation.played.clear();
    rotation.round += 1;
    rotation.order = seededShuffle(rotation.tracks, `${rotation.seed}:${rotation.round}`);
  }
  return null;
}

/**
 * Build contiguous music items covering [gapStart, gapEnd) of a segment.
 * If the manifest has no tracks, one looping fallback item covers the gap.
 */
export function buildMusicGap({
  gapStart,
  gapEnd,
  daypart,
  manifest,
  assetsBase,
  seedKey = 'gap',
  rotation = null,
}) {
  const tracks = Array.isArray(manifest?.tracks) ? manifest.tracks : [];
  const remainingTotal = round3(gapEnd - gapStart);
  if (remainingTotal <= 0.01) return [];

  if (!tracks.length) {
    return [
      {
        id: `loop_${Math.round(gapStart * 1000)}_${seedKey}`,
        kind: 'music',
        title: 'Точка Звучит — музыкальный нон-стоп',
        subtitle: 'Прямой эфир',
        url: fallbackLoopUrl(assetsBase),
        startSec: round3(gapStart),
        duration: remainingTotal,
        fileDuration: FALLBACK_LOOP_DURATION,
        loop: true,
        daypart,
        fadeOutSec: 0,
      },
    ];
  }

  const state = rotation || createMusicRotation(tracks, { seed: `gap:${seedKey}:${Math.round(gapStart)}` });
  const items = [];
  let cursor = round3(gapStart);
  let remaining = remainingTotal;
  let guard = 0;

  while (remaining > 0.02 && guard++ < 200) {
    const pick = pickNextTrack(state, daypart);
    if (!pick) break;
    const dur = round3(Math.min(remaining, pick.duration));
    const isLast = remaining - dur <= 0.05;
    const subtitle = pick.artist
      ? `${pick.artist} • ${DAYPARTS[daypart]?.short || 'Музыка'}`
      : DAYPARTS[daypart]?.title || 'Музыка';
    const item = {
      id: `m_${pick.id}_${Math.round(cursor * 100)}`,
      kind: 'music',
      trackId: pick.id,
      title: pick.title,
      artist: pick.artist || '',
      subtitle,
      url: musicTrackAudioUrl(assetsBase, pick.id),
      startSec: cursor,
      duration: dur,
      fileDuration: pick.duration,
      daypart: pick.daypart || daypart,
      bpm: pick.bpm ?? null,
      license: pick.license || '',
      licenseUrl: pick.licenseUrl || null,
      source: pick.source || 'Jamendo',
      sourceUrl: pick.sourceUrl || null,
      fadeOutSec: isLast ? 0.8 : 0,
    };
    if (pick.duration - dur > 0.15) item.clipped = true;
    items.push(item);
    cursor = round3(cursor + dur);
    remaining = round3(gapEnd - cursor);
  }

  // Absolute safety net: never leave silence at the end of a gap.
  if (remaining > 0.02 && items.length) {
    const last = items[items.length - 1];
    if (last.kind === 'music' && !last.loop && last.fileDuration - last.duration >= remaining - 0.01) {
      last.duration = round3(last.duration + remaining);
      last.clipped = true;
    } else {
      items.push({
        id: `loop_tail_${Math.round(gapStart * 1000)}`,
        kind: 'music',
        title: 'Точка Звучит — музыкальный нон-стоп',
        subtitle: 'Прямой эфир',
        url: fallbackLoopUrl(assetsBase),
        startSec: cursor,
        duration: remaining,
        fileDuration: FALLBACK_LOOP_DURATION,
        loop: true,
        daypart,
        fadeOutSec: 0,
      });
    }
  }
  return items;
}

function speechItem(capsule, startSec) {
  const kind = capsule.kind;
  return {
    id: `c_${capsule.id}`,
    kind: 'speech',
    capsuleId: capsule.id,
    capsuleKind: kind,
    title: String(capsule.title || 'Новости Точки'),
    subtitle:
      kind === 'digest'
        ? 'Дайджест новостей • Точка.by'
        : kind === 'analysis'
          ? 'Разбор по материалам Точки.бай • подготовлен с помощью ИИ'
          : 'Главная тема • Точка.by',
    url: capsuleAudioUrl(capsule.id),
    startSec: round3(startSec),
    duration: round3(capsule.duration),
    link: safeHttpUrl(capsule.link),
    rubric: capsule.rubric || null,
    fadeOutSec: 0,
  };
}

/** Payload for a regular wall-clock segment. */
export function buildRegularSegmentPayload({
  startSec,
  capsule = null,
  manifest,
  assetsBase,
  rotation = null,
  analysisSlots = [40],
  slotKind = undefined,
}) {
  const daypart = daypartFor(startSec);
  const intended = slotKind === undefined ? slotKindFor(startSec, analysisSlots) : slotKind;
  const items = [];
  let cursor = 0;
  let actualSlot = 'music';

  if (intended && capsule && capsule.kind === intended) {
    const dur = Math.min(Math.max(Number(capsule.duration) || 0, 1), SEGMENT_SEC - 5);
    if (dur > 1) {
      items.push(speechItem({ ...capsule, duration: dur }, 0));
      cursor = round3(dur);
      actualSlot = intended;
    }
  }

  items.push(
    ...buildMusicGap({
      gapStart: cursor,
      gapEnd: SEGMENT_SEC,
      daypart,
      manifest,
      assetsBase,
      seedKey: `seg:${startSec}:${actualSlot}`,
      rotation,
    }),
  );

  // Make the segment exactly SEGMENT_SEC long (floating point hygiene).
  if (items.length) {
    const last = items[items.length - 1];
    const total = round3(last.startSec + last.duration);
    const diff = round3(SEGMENT_SEC - total);
    if (Math.abs(diff) > 0.0005 && last.kind === 'music' && !last.loop) {
      last.duration = round3(last.duration + diff);
    }
  }

  return { version: 1, daypart, slot: actualSlot, items };
}

/** Launch block: a short jingle + loop, played after pressing «Запустить эфир». */
export function buildLaunchSegment({ startSec, assetsBase }) {
  return {
    id: `launch_${startSec}`,
    startsAt: startSec,
    endsAt: round3(startSec + LAUNCH_JINGLE_DURATION + LAUNCH_PAD_SEC),
    kind: 'launch',
    payload: {
      version: 1,
      daypart: daypartFor(startSec),
      slot: 'launch',
      items: [
        {
          id: `launch_jingle_${startSec}`,
          kind: 'jingle',
          title: 'Точка Звучит',
          subtitle: 'Портал, который звучит',
          url: launchJingleUrl(assetsBase),
          startSec: 0,
          duration: LAUNCH_JINGLE_DURATION,
          fileDuration: LAUNCH_JINGLE_DURATION,
          fadeOutSec: 0,
        },
        {
          id: `launch_loop_${startSec}`,
          kind: 'music',
          title: 'Эфир начинается',
          subtitle: 'Точка Звучит • прямой эфир',
          url: fallbackLoopUrl(assetsBase),
          startSec: LAUNCH_JINGLE_DURATION,
          duration: LAUNCH_PAD_SEC,
          fileDuration: FALLBACK_LOOP_DURATION,
          loop: true,
          daypart: daypartFor(startSec),
          fadeOutSec: 0,
        },
      ],
    },
  };
}

/** Music-only segment used for emergency mode and for the no-silence fallback. */
export function buildMusicOnlyPayload({ startSec, manifest, assetsBase, seedKey = 'music-only' }) {
  const daypart = daypartFor(startSec);
  return {
    version: 1,
    daypart,
    slot: 'music',
    items: buildMusicGap({
      gapStart: 0,
      gapEnd: SEGMENT_SEC,
      daypart,
      manifest,
      assetsBase,
      seedKey: `${seedKey}:${startSec}`,
    }),
  };
}

export function parsePayload(payload) {
  if (!payload) return null;
  if (typeof payload === 'string') {
    try {
      return JSON.parse(payload);
    } catch {
      return null;
    }
  }
  return payload;
}

/** Speech capsule ids contained in a payload, with their kinds. */
export function extractSpeech(payload) {
  const parsed = parsePayload(payload);
  const items = Array.isArray(parsed?.items) ? parsed.items : [];
  return items
    .filter((it) => it && it.kind === 'speech' && it.capsuleId)
    .map((it) => ({
      id: it.capsuleId,
      kind: SPEECH_KINDS.has(it.capsuleKind)
        ? it.capsuleKind
        : String(it.id || '').includes('digest')
          ? 'digest'
          : String(it.id || '').includes('analysis')
            ? 'analysis'
            : 'main',
    }));
}

/** Music track ids in chronological order contained in an aired segment payload. */
export function extractMusic(payload) {
  const parsed = parsePayload(payload);
  const items = Array.isArray(parsed?.items) ? parsed.items : [];
  const out = [];
  for (const it of items) {
    if (!it || it.kind !== 'music' || it.loop) continue;
    let id = it.trackId ? String(it.trackId) : '';
    if (!id) {
      const m = /^m_(.+)_\d+$/.exec(String(it.id || ''));
      if (m) id = m[1];
    }
    if (id) out.push({ id, artist: it.artist ? String(it.artist) : null });
  }
  return out;
}

/**
 * Assign capsules to upcoming speech slots.
 * - Recent already-aired capsules (recentRows) seed usage counts so a rebuild never
 *   puts the same fresh story back-to-back.
 * - Least-used capsule wins; ties go to the newest capsule.
 * - Analysis slots use an analysis capsule when available, otherwise fall back to main.
 */
export function assignCapsules(segmentStarts, capsules, recentRows = [], opts = {}) {
  const analysisSlots = Array.isArray(opts.analysisSlots) ? opts.analysisSlots : analysisSlotsFor(opts.settings || {});
  const eligible = (capsules || []).filter(
    (c) => c && c.id && SPEECH_KINDS.has(c.kind) && Number(c.active ?? 1) !== 0 && Number(c.duration) > 1,
  );

  const usage = { digest: new Map(), main: new Map(), analysis: new Map() };
  const last = { digest: null, main: null, analysis: null };
  const bump = (id, kind) => {
    if (!SPEECH_KINDS.has(kind)) return;
    usage[kind].set(id, (usage[kind].get(id) || 0) + 1);
    last[kind] = id;
  };

  const orderedRecent = (recentRows || [])
    .slice()
    .sort((a, b) => (a.starts_at ?? a.startsAt ?? 0) - (b.starts_at ?? b.startsAt ?? 0));
  for (const row of orderedRecent) {
    for (const s of extractSpeech(row.payload)) bump(s.id, s.kind);
  }

  const assigned = new Map();
  const sortedStarts = segmentStarts.slice().sort((a, b) => a - b);
  for (const start of sortedStarts) {
    let kind = slotKindFor(start, analysisSlots);
    if (!kind) continue;
    let candidates = eligible.filter((c) => c.kind === kind);
    if (!candidates.length && kind === 'analysis') {
      kind = 'main';
      candidates = eligible.filter((c) => c.kind === 'main');
    }
    if (!candidates.length) continue;
    const counts = usage[kind];
    const sorted = candidates.slice().sort((a, b) => {
      const ua = counts.get(a.id) || 0;
      const ub = counts.get(b.id) || 0;
      if (ua !== ub) return ua - ub;
      const ca = Number(a.created_at ?? a.createdAt ?? 0);
      const cb = Number(b.created_at ?? b.createdAt ?? 0);
      if (ca !== cb) return cb - ca;
      return String(a.id).localeCompare(String(b.id));
    });
    let pick = sorted[0];
    if (sorted.length > 1 && pick.id === last[kind]) pick = sorted[1];
    bump(pick.id, kind);
    assigned.set(start, pick);
  }
  return assigned;
}

/**
 * Pure planning step used by the Worker and tests.
 *
 * @param {object} opts
 * @param {number} opts.now epoch seconds
 * @param {number} opts.horizonSec how far ahead to build (seconds)
 * @param {Array}  opts.recentRows D1 segment rows from the last ~72h (aired + current)
 * @param {boolean} opts.currentExists whether the regular segment for the current ten-minute span exists
 * @param {Array}  opts.capsules capsule rows
 * @param {object} opts.manifest normalized music manifest
 * @param {string} opts.assetsBase public static base URL
 * @param {object} opts.settings Worker settings (analysis_frequency, analysis_format)
 */
export function planSchedule({
  now,
  horizonSec,
  recentRows = [],
  currentExists = false,
  capsules = [],
  manifest,
  assetsBase,
  settings = {},
}) {
  const curStart = segmentStartSec(now);
  const horizonEnd = now + horizonSec;
  const starts = [];
  if (!currentExists) starts.push(curStart);
  for (let s = curStart + SEGMENT_SEC; s < horizonEnd; s += SEGMENT_SEC) starts.push(s);

  const analysisSlots = analysisSlotsFor(settings);
  const recent = (recentRows || []).filter((r) => (r.kind || 'regular') === 'regular');
  const assigned = assignCapsules(starts, capsules, recent, { analysisSlots });

  // Reconstruct the aired music history (oldest -> newest) so a rebuild continues
  // the current rotation round instead of restarting a fresh shuffle.
  const orderedRecent = recent
    .slice()
    .sort((a, b) => Number(a.starts_at ?? a.startsAt ?? 0) - Number(b.starts_at ?? b.startsAt ?? 0));
  const history = [];
  for (const row of orderedRecent) {
    const start = Number(row.starts_at ?? row.startsAt ?? 0);
    if (start > now) continue;
    history.push(...extractMusic(row.payload));
  }
  const tracks = Array.isArray(manifest?.tracks) ? manifest.tracks : [];
  const rotation = createMusicRotation(tracks, {
    seed: `deck:${Math.floor(curStart / 86400)}`,
    history,
  });

  const rows = [];
  for (const start of starts) {
    const capsule = assigned.get(start) || null;
    const payload = buildRegularSegmentPayload({
      startSec: start,
      capsule,
      manifest,
      assetsBase,
      rotation,
      slotKind: capsule ? capsule.kind : 'music',
    });
    rows.push({
      id: `seg_${start}`,
      startsAt: start,
      endsAt: start + SEGMENT_SEC,
      kind: 'regular',
      payload,
    });
  }
  return {
    rows,
    curStart,
    keptCurrent: currentExists,
    horizonEnd,
    builtCount: rows.length,
    analysisSlots,
  };
}
