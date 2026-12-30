// Music manifest and static fallback constants.
// The fallback audio files live in public/media/fallback/ and are served as Worker static assets.
// Music tracks themselves are stored in KV and streamed through /api/audio/music/:id.m4a.

import { isValidDaypart } from './time.js';

export const FALLBACK_LOOP_FILE = 'loop.m4a';
export const FALLBACK_JINGLE_FILE = 'launch.m4a';
// Keep these durations in sync with the actual files (checked by scripts/check_assets.mjs).
export const FALLBACK_LOOP_DURATION = 20;
export const LAUNCH_JINGLE_DURATION = 4.6;
export const LAUNCH_PAD_SEC = 10;

export const MAX_HORIZON_SEC = 36 * 3600;
export const DEFAULT_HORIZON_SEC = 24 * 3600;

export function assetUrl(assetsBase, path) {
  const base = String(assetsBase || '').replace(/\/+$/, '');
  const suffix = String(path || '').replace(/^\/+/, '');
  return base ? `${base}/${suffix}` : `/${suffix}`;
}

export function fallbackLoopUrl(assetsBase) {
  return assetUrl(assetsBase, `/media/fallback/${FALLBACK_LOOP_FILE}`);
}

export function launchJingleUrl(assetsBase) {
  return assetUrl(assetsBase, `/media/fallback/${FALLBACK_JINGLE_FILE}`);
}

export function musicTrackAudioUrl(assetsBase, id) {
  return assetUrl(assetsBase, `/api/audio/music/${encodeURIComponent(id)}.m4a`);
}

export function capsuleAudioUrl(id) {
  return `/api/audio/capsule/${encodeURIComponent(id)}.m4a`;
}

export function emptyManifest() {
  return { version: 1, updatedAt: null, tracks: [] };
}

const SAFE_FILE_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(m4a|aac|mp3)$/i;
const SAFE_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$/;

/**
 * Validate and normalize a music manifest. Invalid tracks are dropped silently;
 * the manifest is untrusted JSON arriving through an authenticated endpoint or static file.
 */
export function normalizeManifest(raw) {
  if (!raw || typeof raw !== 'object') return emptyManifest();
  const inputTracks = Array.isArray(raw.tracks) ? raw.tracks : [];
  const seen = new Set();
  const tracks = [];
  for (const t of inputTracks) {
    if (!t || typeof t !== 'object') continue;
    const id = String(t.id || '').trim();
    const file = String(t.file || '').trim();
    if (!SAFE_ID_RE.test(id) || !SAFE_FILE_RE.test(file)) continue;
    if (seen.has(id)) continue;
    const duration = Number(t.duration);
    const bpm = Number(t.bpm);
    if (!Number.isFinite(duration) || duration < 8 || duration > 600) continue;
    const daypart = isValidDaypart(t.daypart) ? t.daypart : 'day';
    const title = cleanText(t.title, 120) || 'Без названия';
    const subtitle = cleanText(t.subtitle, 160) || '';
    const genres = Array.isArray(t.genres)
      ? t.genres.map((g) => cleanText(g, 40)).filter(Boolean).slice(0, 6)
      : [];
    seen.add(id);
    tracks.push({
      id,
      title,
      subtitle,
      file,
      duration: Math.round(duration * 1000) / 1000,
      bpm: Number.isFinite(bpm) && bpm > 0 && bpm < 260 ? Math.round(bpm) : null,
      daypart,
      genres,
      energy: t.energy == null ? null : Number(t.energy),
      lufs: t.lufs == null ? null : Number(t.lufs),
      generatedAt: t.generatedAt ? String(t.generatedAt).slice(0, 40) : null,
      source: t.source ? String(t.source).slice(0, 80) : 'ACE-Step 1.5',
      license: t.license ? String(t.license).slice(0, 120) : 'AI-generated (ACE-Step 1.5, MIT)',
    });
  }
  return {
    version: 1,
    updatedAt: raw.updatedAt ? String(raw.updatedAt).slice(0, 40) : null,
    tracks,
  };
}

export function cleanText(value, maxLen = 300) {
  if (value == null) return '';
  return String(value)
    .replace(/[\u0000-\u001f\u007f]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, maxLen);
}

/** Summary counters for admin. */
export function manifestSummary(manifest) {
  const tracks = manifest?.tracks || [];
  const byDaypart = {};
  let totalSec = 0;
  for (const t of tracks) {
    byDaypart[t.daypart] = (byDaypart[t.daypart] || 0) + 1;
    totalSec += t.duration || 0;
  }
  return {
    trackCount: tracks.length,
    totalSec: Math.round(totalSec),
    totalMin: Math.round(totalSec / 60),
    byDaypart,
    updatedAt: manifest?.updatedAt || null,
  };
}
