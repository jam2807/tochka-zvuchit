import test from 'node:test';
import assert from 'node:assert/strict';

import {
  SEGMENT_SEC,
  daypartFor,
  minskClock,
  minskMinute,
  segmentStartSec,
  slotKindFor,
} from '../src/time.js';
import {
  assignCapsules,
  buildLaunchSegment,
  buildMusicGap,
  buildMusicOnlyPayload,
  buildRegularSegmentPayload,
  parsePayload,
  planSchedule,
  seededShuffle,
} from '../src/schedule.js';
import {
  FALLBACK_LOOP_DURATION,
  LAUNCH_JINGLE_DURATION,
  LAUNCH_PAD_SEC,
  normalizeManifest,
} from '../src/manifest.js';

// 2026-12-30 07:00:00 in Minsk (UTC+3) = 2026-12-30 04:00:00 UTC
const MINSK_0700 = Date.UTC(2026, 11, 30, 4, 0, 0) / 1000;
const ASSETS = 'https://tochka-zvuchit.jam85.workers.dev';

function makeManifest(count = 8, duration = 130) {
  const dayparts = ['morning', 'day', 'evening', 'attention', 'night'];
  const tracks = [];
  for (let i = 0; i < count; i++) {
    tracks.push({
      id: `t${i}`,
      title: `Трек ${i}`,
      file: `track_${i}.m4a`,
      duration: duration + ((i * 7) % 30),
      daypart: dayparts[i % dayparts.length],
      bpm: 100 + i,
    });
  }
  return { version: 1, updatedAt: '2026-12-30T00:00:00Z', tracks };
}

function makeCapsules() {
  const base = 1798599600;
  return [
    { id: 'dig-1', kind: 'digest', title: 'Дайджест 1', duration: 62.5, created_at: base + 300, active: 1, link: 'https://tochka.by/a' },
    { id: 'dig-2', kind: 'digest', title: 'Дайджест 2', duration: 58, created_at: base + 200, active: 1 },
    { id: 'dig-3', kind: 'digest', title: 'Дайджест 3', duration: 65, created_at: base + 100, active: 1 },
    { id: 'main-1', kind: 'main', title: 'Главная 1', duration: 44, created_at: base + 400, active: 1 },
    { id: 'main-2', kind: 'main', title: 'Главная 2', duration: 47.25, created_at: base + 150, active: 1 },
  ];
}

test('Minsk wall-clock grid and dayparts', () => {
  assert.equal(minskClock(MINSK_0700), '07:00');
  assert.equal(minskMinute(MINSK_0700), 0);
  assert.equal(daypartFor(MINSK_0700), 'morning');
  assert.equal(daypartFor(MINSK_0700 + 3 * 3600 - 1), 'morning'); // 09:59:59
  assert.equal(daypartFor(MINSK_0700 + 3 * 3600), 'day'); // 10:00
  assert.equal(daypartFor(MINSK_0700 + 10 * 3600), 'evening'); // 17:00
  assert.equal(daypartFor(MINSK_0700 + 13 * 3600), 'attention'); // 20:00
  assert.equal(daypartFor(MINSK_0700 + 16 * 3600), 'night'); // 23:00
  assert.equal(daypartFor(MINSK_0700 - 1), 'night'); // 06:59:59
});

test('slot grid: :00/:30 digest, :10/:40 main, :20/:50 music', () => {
  const kinds = [];
  for (let i = 0; i < 6; i++) kinds.push(slotKindFor(MINSK_0700 + i * 600));
  assert.deepEqual(kinds, ['digest', 'main', null, 'digest', 'main', null]);
  assert.equal(segmentStartSec(MINSK_0700 + 599), MINSK_0700);
  assert.equal(segmentStartSec(MINSK_0700 + 600), MINSK_0700 + 600);
});

test('normalizeManifest drops unsafe files and invalid durations', () => {
  const m = normalizeManifest({
    tracks: [
      { id: 'ok', title: 'Ок', file: 'ok.m4a', duration: 120, daypart: 'morning', bpm: 118 },
      { id: 'bad-path', title: 'Bad', file: '../evil.m4a', duration: 120, daypart: 'day' },
      { id: 'bad-dur', title: 'Bad', file: 'x.m4a', duration: 2, daypart: 'day' },
      { id: 'bad-kind', title: 'Bad', file: 'y.m4a', duration: 100, daypart: 'nope' },
      { id: 'ok', title: 'Duplicate', file: 'dup.m4a', duration: 100, daypart: 'day' },
    ],
  });
  assert.equal(m.tracks.length, 2);
  assert.equal(m.tracks[0].daypart, 'morning');
  assert.equal(m.tracks[1].daypart, 'day');
});

test('buildMusicGap covers a gap without holes and clips the tail', () => {
  const manifest = normalizeManifest(makeManifest(6, 130));
  const items = buildMusicGap({
    gapStart: 55.5,
    gapEnd: 600,
    daypart: 'morning',
    manifest,
    assetsBase: ASSETS,
    seedKey: 'test',
  });
  assert.ok(items.length >= 3);
  assert.equal(items[0].startSec, 55.5);
  let cursor = 55.5;
  for (const it of items) {
    assert.ok(Math.abs(it.startSec - cursor) < 0.01, `gap at ${cursor} vs ${it.startSec}`);
    assert.ok(it.duration > 0);
    assert.ok(it.url.startsWith(ASSETS + '/api/audio/music/'));
    cursor = it.startSec + it.duration;
  }
  assert.ok(Math.abs(cursor - 600) < 0.01, `ends at ${cursor}`);
  const last = items[items.length - 1];
  assert.ok(last.fadeOutSec > 0);
  // no duplicate track ids inside a segment
  assert.equal(new Set(items.map((i) => i.id.split('_')[1])).size, items.length);
});

test('empty manifest still fills the segment with looping fallback audio', () => {
  const items = buildMusicGap({
    gapStart: 60,
    gapEnd: 600,
    daypart: 'night',
    manifest: { tracks: [] },
    assetsBase: ASSETS,
    seedKey: 'empty',
  });
  assert.equal(items.length, 1);
  assert.equal(items[0].loop, true);
  assert.equal(items[0].fileDuration, FALLBACK_LOOP_DURATION);
  assert.equal(items[0].startSec, 60);
  assert.equal(items[0].duration, 540);
  assert.ok(items[0].url.endsWith('/media/fallback/loop.m4a'));
});

test('regular segment: speech first, music fills to 600s, speech duration respected', () => {
  const manifest = normalizeManifest(makeManifest(12, 140));
  const capsule = { id: 'dig-1', kind: 'digest', title: 'Дайджест', duration: 63.4, link: 'https://tochka.by/articles/x' };
  const payload = buildRegularSegmentPayload({ startSec: MINSK_0700, capsule, manifest, assetsBase: ASSETS });
  assert.equal(payload.slot, 'digest');
  assert.equal(payload.daypart, 'morning');
  assert.equal(payload.items[0].kind, 'speech');
  assert.equal(payload.items[0].startSec, 0);
  assert.equal(payload.items[0].duration, 63.4);
  assert.equal(payload.items[0].url, '/api/audio/capsule/dig-1.m4a');
  assert.equal(payload.items[0].link, 'https://tochka.by/articles/x');
  assert.equal(payload.items[1].kind, 'music');
  assert.equal(payload.items[1].startSec, 63.4);
  const total = payload.items.reduce((s, i) => s + i.duration, 0);
  assert.ok(Math.abs(total - 600) < 0.02, `total=${total}`);
  // contiguity
  let cursor = 0;
  for (const it of payload.items) {
    assert.ok(Math.abs(it.startSec - cursor) < 0.01);
    cursor = it.startSec + it.duration;
  }
  assert.ok(Math.abs(cursor - 600) < 0.02);
});

test('regular segment without speech slot ignores capsule and is music only', () => {
  const manifest = normalizeManifest(makeManifest(8, 120));
  const capsule = { id: 'dig-1', kind: 'digest', title: 'Дайджест', duration: 60 };
  const at0720 = MINSK_0700 + 2 * 600; // 07:20
  const payload = buildRegularSegmentPayload({ startSec: at0720, capsule, manifest, assetsBase: ASSETS });
  assert.equal(payload.slot, 'music');
  assert.ok(payload.items.every((i) => i.kind === 'music'));
  assert.equal(payload.items[0].startSec, 0);
});

test('assignCapsules prioritizes newest, avoids immediate repeats, respects recent usage', () => {
  const capsules = makeCapsules();
  const starts = [];
  for (let i = 0; i < 6; i++) starts.push(MINSK_0700 + i * 600);
  const assigned = assignCapsules(starts, capsules, []);
  // First digest slot gets newest digest, first main slot gets newest main
  assert.equal(assigned.get(starts[0]).id, 'dig-1');
  assert.equal(assigned.get(starts[1]).id, 'main-1');
  assert.equal(assigned.get(starts[3]).id, 'dig-2');
  assert.equal(assigned.get(starts[4]).id, 'main-2');
  assert.equal(assigned.get(starts[2]), undefined);
  assert.equal(assigned.get(starts[5]), undefined);

  // If dig-1 is currently airing, next digest slot must not repeat it right away
  const recent = [{ starts_at: MINSK_0700, ends_at: MINSK_0700 + 600, kind: 'regular', payload: { items: [{ kind: 'speech', capsuleId: 'dig-1', capsuleKind: 'digest' }] } }];
  const starts2 = [MINSK_0700 + 600, MINSK_0700 + 1200, MINSK_0700 + 1800, MINSK_0700 + 2400];
  const assigned2 = assignCapsules(starts2, capsules, recent);
  assert.equal(assigned2.get(starts2[0]).id, 'main-1');
  assert.equal(assigned2.get(starts2[1]), undefined);
  assert.notEqual(assigned2.get(starts2[2]).id, 'dig-1');
  assert.equal(assigned2.get(starts2[2]).id, 'dig-2'); // dig-1 count=1, dig-2 count=0 newest among unused
  assert.equal(assigned2.get(starts2[3]).id, 'main-2');
});

test('launch segment: jingle then loop, exact total duration', () => {
  const row = buildLaunchSegment({ startSec: 1798600000, assetsBase: ASSETS });
  assert.equal(row.kind, 'launch');
  assert.equal(row.payload.items.length, 2);
  assert.equal(row.payload.items[0].kind, 'jingle');
  assert.equal(row.payload.items[0].url, ASSETS + '/media/fallback/launch.m4a');
  assert.equal(row.payload.items[1].kind, 'music');
  assert.equal(row.payload.items[1].loop, true);
  assert.equal(row.payload.items[1].startSec, LAUNCH_JINGLE_DURATION);
  assert.equal(row.payload.items[1].duration, LAUNCH_PAD_SEC);
  assert.equal(row.endsAt, 1798600000 + LAUNCH_JINGLE_DURATION + LAUNCH_PAD_SEC);
});

test('emergency/music-only payload is 600s of music and nothing else', () => {
  const manifest = normalizeManifest(makeManifest(10, 150));
  const payload = buildMusicOnlyPayload({ startSec: MINSK_0700, manifest, assetsBase: ASSETS, seedKey: 'emergency' });
  assert.equal(payload.slot, 'music');
  assert.ok(payload.items.every((i) => i.kind === 'music'));
  const total = payload.items.reduce((s, i) => s + i.duration, 0);
  assert.ok(Math.abs(total - SEGMENT_SEC) < 0.02);
});

test('planSchedule keeps started segment immutable and rebuilds only the future', () => {
  const manifest = normalizeManifest(makeManifest(15, 140));
  const capsules = makeCapsules();
  const now = MINSK_0700 + 125; // 07:02:05, inside 07:00 segment
  const currentRow = {
    id: `seg_${MINSK_0700}`,
    starts_at: MINSK_0700,
    ends_at: MINSK_0700 + 600,
    kind: 'regular',
    payload: JSON.stringify({ version: 1, daypart: 'morning', slot: 'digest', items: [{ kind: 'speech', capsuleId: 'dig-3', capsuleKind: 'digest' }] }),
  };
  const plan = planSchedule({
    now,
    horizonSec: 3600,
    recentRows: [currentRow],
    currentExists: true,
    capsules,
    manifest,
    assetsBase: ASSETS,
  });
  // next hour -> 6 future segments, current untouched
  assert.equal(plan.keptCurrent, true);
  assert.equal(plan.rows.length, 6);
  assert.equal(plan.rows[0].startsAt, MINSK_0700 + 600);
  assert.ok(plan.rows.every((r) => r.startsAt > now));
  assert.ok(plan.rows.every((r) => r.id !== currentRow.id));
  // the current capsule (dig-3) must not open the next digest slot at 07:30
  const nextDigest = plan.rows.find((r) => r.startsAt === MINSK_0700 + 1800);
  const firstItem = nextDigest.payload.items[0];
  assert.equal(firstItem.kind, 'speech');
  assert.notEqual(firstItem.capsuleId, 'dig-3');
  // each future payload is self-consistent
  for (const r of plan.rows) {
    const p = parsePayload(r.payload);
    const total = p.items.reduce((s, i) => s + i.duration, 0);
    assert.ok(Math.abs(total - 600) < 0.02);
  }
});

test('planSchedule builds the current segment when it is missing (fresh start)', () => {
  const manifest = normalizeManifest(makeManifest(10, 130));
  const plan = planSchedule({
    now: MINSK_0700 + 125,
    horizonSec: 1200,
    recentRows: [],
    currentExists: false,
    capsules: makeCapsules(),
    manifest,
    assetsBase: ASSETS,
  });
  assert.equal(plan.keptCurrent, false);
  assert.equal(plan.rows[0].startsAt, MINSK_0700);
  assert.equal(plan.rows.length, 3); // current + 2 future within 20 minutes
});

test('seededShuffle is deterministic and keeps all entries', () => {
  const arr = [1, 2, 3, 4, 5, 6, 7, 8];
  const a = seededShuffle(arr, 'seed');
  const b = seededShuffle(arr, 'seed');
  const c = seededShuffle(arr, 'other');
  assert.deepEqual(a, b);
  assert.notDeepEqual(a, c);
  assert.deepEqual(a.slice().sort((x, y) => x - y), arr);
});
