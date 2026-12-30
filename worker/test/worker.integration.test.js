import test from 'node:test';
import assert from 'node:assert/strict';

import worker from '../src/index.js';
import { buildNowResponse, rebuildSchedule, setSetting } from '../src/store.js';
import { createEnv, withFetch, jsonResponse, insertCapsule, sampleM4a } from '../test-support/fakes.js';

const BASE = 'https://api.test';
const ASSETS = 'https://tochka-zvuchit.jam85.workers.dev';

const DAYPARTS = ['morning', 'day', 'evening', 'attention', 'night'];

function makeManifest(count = 14) {
  const tracks = [];
  for (let i = 0; i < count; i++) {
    tracks.push({
      id: `track_${i}`,
      title: `Трек ${i}`,
      artist: `Артист ${i % 4}`,
      subtitle: `Артист ${i % 4}`,
      file: `track_${i}.m4a`,
      duration: 130 + (i % 5) * 10,
      bpm: 100 + i,
      daypart: DAYPARTS[i % DAYPARTS.length],
      genres: ['indie electronic'],
      energy: 0.7,
      lufs: -16,
      addedAt: '2026-12-30T00:00:00Z',
      source: 'Jamendo',
      sourceUrl: `https://www.jamendo.com/track/${i + 1}`,
      license: 'CC BY 4.0',
      licenseUrl: 'https://creativecommons.org/licenses/by/4.0/',
    });
  }
  return { version: 1, updatedAt: '2026-12-30T00:00:00Z', tracks };
}

function makeRequest(path, { method = 'GET', token, body, headers = {} } = {}) {
  const h = { ...headers };
  if (token) h.Authorization = `Bearer ${token}`;
  const init = { method, headers: h };
  if (body !== undefined) {
    h['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  return new Request(BASE + path, init);
}

async function call(env, path, opts) {
  const res = await worker.fetch(makeRequest(path, opts), env, {});
  const text = await res.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    json = null;
  }
  return { res, json, text };
}

async function raw(env, path, opts) {
  return worker.fetch(makeRequest(path, opts), env, {});
}

function notFound() {
  return new Response('not found', { status: 404 });
}

test('public routes, CORS preflight and auth guards', async () => {
  const env = createEnv();
  await withFetch(
    async (url) => (url.endsWith('/music/manifest.json') ? jsonResponse(makeManifest()) : notFound()),
    async () => {
      const health = await call(env, '/api/health');
      assert.equal(health.res.status, 200);
      assert.equal(health.json.ok, true);
      assert.equal(health.json.station, 'Точка Звучит');

      const now = await call(env, '/api/now');
      assert.equal(now.res.status, 200);
      assert.equal(now.json.live, false);
      assert.equal(now.json.mode, 'off');
      assert.equal(now.json.block, null);
      assert.equal(now.json.station.name, 'Точка Звучит');
      assert.equal(now.res.headers.get('Access-Control-Allow-Origin'), '*');

      const pre = await worker.fetch(new Request(BASE + '/api/now', { method: 'OPTIONS' }), env, {});
      assert.equal(pre.status, 204);
      assert.equal(pre.headers.get('Access-Control-Allow-Origin'), '*');
      assert.match(pre.headers.get('Access-Control-Allow-Methods'), /POST/);
      assert.match(pre.headers.get('Access-Control-Allow-Headers'), /Authorization/);

      const method = await call(env, '/api/now', { method: 'POST' });
      assert.equal(method.res.status, 405);
      assert.equal(method.res.headers.get('Allow'), 'GET, OPTIONS');

      // Admin routes require the admin token.
      assert.equal((await call(env, '/api/admin/status')).res.status, 401);
      assert.equal((await call(env, '/api/admin/status', { token: 'wrong' })).res.status, 401);
      const status = await call(env, '/api/admin/status', { token: env.ADMIN_TOKEN });
      assert.equal(status.res.status, 200);
      assert.equal(status.json.ok, true);
      assert.equal(status.json.settings.enabled, false);
      assert.equal(status.json.settings.mode, 'live');
      assert.equal(status.json.config.githubConfigured, false);
      assert.ok(!status.text.includes(env.ADMIN_TOKEN), 'admin token must never be echoed');
      assert.ok(!status.text.includes(env.PIPELINE_TOKEN), 'pipeline token must never be echoed');

      // Pipeline routes require the pipeline token; the admin token does not work there.
      assert.equal((await call(env, '/api/pipeline/check', { method: 'POST', body: { guids: [] } })).res.status, 401);
      assert.equal(
        (await call(env, '/api/pipeline/check', { method: 'POST', token: env.ADMIN_TOKEN, body: { guids: [] } })).res.status,
        401,
      );
      const check = await call(env, '/api/pipeline/check', {
        method: 'POST',
        token: env.PIPELINE_TOKEN,
        body: { guids: [] },
      });
      assert.equal(check.res.status, 200);
      assert.deepEqual(check.json.new, []);
      assert.deepEqual(check.json.recent, []);
      assert.equal(
        (await call(env, '/api/pipeline/ingest', { method: 'POST', token: env.ADMIN_TOKEN, body: { capsules: [] } })).res
          .status,
        401,
      );
      assert.equal(
        (await call(env, '/api/pipeline/report', { method: 'POST', token: env.ADMIN_TOKEN, body: { message: 'x' } })).res
          .status,
        401,
      );

      const missing = await call(env, '/api/nope');
      assert.equal(missing.res.status, 404);
      assert.equal(missing.json.error, 'not_found');
    },
  );
});

test('capsule ingest stores KV/D1 rows; audio supports Range, HEAD and CORS', async () => {
  const env = createEnv();
  await withFetch(notFound, async () => {
    const audio = sampleM4a(9000, 7);
    const link = 'https://tochka.by/articles/economics/banki/';
    const payload = {
      capsules: [
        {
          id: 'cap_test_digest',
          kind: 'digest',
          title: 'Банки и вклады',
          text: 'Новые ориентиры затронут несколько сфер банковской деятельности.',
          rubric: 'Деньги',
          voice: 'dmitri',
          duration: 42.5,
          audioBase64: Buffer.from(audio).toString('base64'),
          link,
          publishedAt: 1798599900,
          sources: [{ guid: link, title: 'Банки и вклады', link }],
        },
      ],
    };

    assert.equal(
      (await call(env, '/api/pipeline/ingest', { method: 'POST', body: payload })).res.status,
      401,
    );
    assert.equal(
      (await call(env, '/api/pipeline/ingest', { method: 'POST', token: 'wrong', body: payload })).res.status,
      401,
    );

    const ing = await call(env, '/api/pipeline/ingest', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: payload,
    });
    assert.equal(ing.res.status, 200);
    assert.equal(ing.json.ok, true);
    assert.equal(ing.json.stored.length, 1);
    assert.equal(ing.json.stored[0].id, 'cap_test_digest');
    assert.equal(ing.json.stored[0].bytes, 9000);

    const kvEntry = await env.CAPSULES.get('capsule:cap_test_digest', 'arrayBuffer');
    assert.equal(kvEntry.byteLength, 9000);
    const row = env.DB.prepare('SELECT * FROM capsules WHERE id = ?').bind('cap_test_digest').first();
    assert.equal(row.kind, 'digest');
    assert.equal(row.rubric, 'Деньги');
    assert.equal(row.duration, 42.5);
    assert.equal(row.link, link);
    const seenRow = env.DB.prepare('SELECT * FROM seen WHERE guid = ?').bind(link).first();
    assert.equal(seenRow.capsule_id, 'cap_test_digest');
    assert.equal(seenRow.kind, 'digest');

    // Full audio.
    const full = await raw(env, '/api/audio/capsule/cap_test_digest.m4a');
    assert.equal(full.status, 200);
    assert.equal(full.headers.get('Content-Type'), 'audio/mp4');
    assert.equal(full.headers.get('Content-Length'), '9000');
    assert.equal(full.headers.get('Accept-Ranges'), 'bytes');
    assert.equal(full.headers.get('Access-Control-Allow-Origin'), '*');
    assert.equal(full.headers.get('Cross-Origin-Resource-Policy'), 'cross-origin');
    assert.match(full.headers.get('Cache-Control'), /immutable/);
    const fullBytes = new Uint8Array(await full.arrayBuffer());
    assert.equal(fullBytes.byteLength, 9000);
    assert.deepEqual(fullBytes.subarray(0, 12), audio.subarray(0, 12));

    // Closed range.
    const part = await raw(env, '/api/audio/capsule/cap_test_digest.m4a', { headers: { Range: 'bytes=100-199' } });
    assert.equal(part.status, 206);
    assert.equal(part.headers.get('Content-Range'), 'bytes 100-199/9000');
    assert.equal(part.headers.get('Content-Length'), '100');
    const partBytes = new Uint8Array(await part.arrayBuffer());
    assert.equal(partBytes.byteLength, 100);
    assert.ok(partBytes.every((b) => b === 7));

    // Suffix range.
    const suffix = await raw(env, '/api/audio/capsule/cap_test_digest.m4a', { headers: { Range: 'bytes=-50' } });
    assert.equal(suffix.status, 206);
    assert.equal(suffix.headers.get('Content-Range'), 'bytes 8950-8999/9000');
    assert.equal((await suffix.arrayBuffer()).byteLength, 50);

    // Open-ended range.
    const open = await raw(env, '/api/audio/capsule/cap_test_digest.m4a', { headers: { Range: 'bytes=8990-' } });
    assert.equal(open.status, 206);
    assert.equal(open.headers.get('Content-Range'), 'bytes 8990-8999/9000');
    assert.equal((await open.arrayBuffer()).byteLength, 10);

    // Unsatisfiable range.
    const bad = await raw(env, '/api/audio/capsule/cap_test_digest.m4a', { headers: { Range: 'bytes=9000-' } });
    assert.equal(bad.status, 416);
    assert.equal(bad.headers.get('Content-Range'), 'bytes */9000');

    // HEAD.
    const head = await raw(env, '/api/audio/capsule/cap_test_digest.m4a', { method: 'HEAD' });
    assert.equal(head.status, 200);
    assert.equal(head.headers.get('Content-Length'), '9000');
    assert.equal((await head.arrayBuffer()).byteLength, 0);

    // Missing capsule.
    assert.equal((await raw(env, '/api/audio/capsule/nope.m4a')).status, 404);

    // Check endpoint returns only unseen guids plus recent capsules.
    const newGuid = 'https://tochka.by/articles/economics/new-story/';
    const check = await call(env, '/api/pipeline/check', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: { guids: [link, newGuid] },
    });
    assert.equal(check.res.status, 200);
    assert.deepEqual(check.json.new, [newGuid]);
    assert.equal(check.json.recent.length, 1);
    assert.equal(check.json.recent[0].id, 'cap_test_digest');
    assert.equal(check.json.recent[0].kind, 'digest');
    assert.deepEqual(check.json.recent[0].sourceGuids, [link]);

    const check2 = await call(env, '/api/pipeline/check', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: { guids: [link] },
    });
    assert.deepEqual(check2.json.new, []);

    // Validation errors.
    const zeros = Buffer.alloc(9000, 0).toString('base64');
    const badAudio = await call(env, '/api/pipeline/ingest', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: {
        capsules: [
          {
            id: 'cap_bad',
            kind: 'main',
            title: 'Плохое аудио',
            text: 'Достаточно длинный текст для проверки.',
            duration: 30,
            audioBase64: zeros,
          },
        ],
      },
    });
    assert.equal(badAudio.res.status, 400);
    assert.equal(badAudio.json.error, 'invalid_audio');

    const badDuration = await call(env, '/api/pipeline/ingest', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: {
        capsules: [
          {
            id: 'cap_short',
            kind: 'main',
            title: 'Слишком коротко',
            text: 'Достаточно длинный текст для проверки.',
            duration: 5,
            audioBase64: Buffer.from(audio).toString('base64'),
          },
        ],
      },
    });
    assert.equal(badDuration.res.status, 400);

    const seven = Array.from({ length: 7 }, (_, i) => ({
      id: `cap_many_${i}`,
      kind: 'digest',
      title: 'Много капсул',
      text: 'Достаточно длинный текст для проверки.',
      duration: 30,
      audioBase64: Buffer.from(audio).toString('base64'),
    }));
    const tooMany = await call(env, '/api/pipeline/ingest', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: { capsules: seven },
    });
    assert.equal(tooMany.res.status, 400);
  });
});

test('admin lifecycle: start jingle, status, stop, emergency, rebuild, music sync', async () => {
  const env = createEnv({
    GITHUB_TOKEN: 'test-github-token-4d2e',
    ASSETS_BASE: ASSETS,
  });
  const dispatchCalls = [];
  const handler = async (url, init, c) => {
    if (url.startsWith('https://api.github.com/')) {
      dispatchCalls.push({ url, method: c.method, headers: c.headers, body: c.body ? JSON.parse(c.body) : null });
      return new Response(null, { status: 204 });
    }
    return notFound();
  };

  await withFetch(handler, async () => {
    assert.equal((await call(env, '/api/admin/start', { method: 'POST', body: {} })).res.status, 401);
    assert.equal((await call(env, '/api/admin/stop', { method: 'POST', body: {} })).res.status, 401);

    const start = await call(env, '/api/admin/start', {
      method: 'POST',
      token: env.ADMIN_TOKEN,
      body: {},
    });
    assert.equal(start.res.status, 200);
    assert.equal(start.json.ok, true);
    assert.equal(start.json.started, true);
    assert.equal(start.json.mode, 'live');
    assert.match(start.json.launch.id, /^launch_\d+$/);
    assert.ok(start.json.rebuild.built >= 140, `expected ~144 segments, got ${start.json.rebuild.built}`);
    assert.equal(start.json.rebuild.currentIncluded, true);
    assert.equal(start.json.dispatch.ok, true);
    assert.equal(dispatchCalls.length, 1);
    assert.equal(
      dispatchCalls[0].url,
      'https://api.github.com/repos/jam2807/tochka-zvuchit/actions/workflows/news.yml/dispatches',
    );
    assert.equal(dispatchCalls[0].method, 'POST');
    assert.equal(dispatchCalls[0].headers.Authorization, 'Bearer test-github-token-4d2e');
    assert.deepEqual(dispatchCalls[0].body, { ref: 'main', inputs: { reason: 'admin-start' } });

    const now1 = await call(env, '/api/now');
    assert.equal(now1.json.live, true);
    assert.equal(now1.json.mode, 'live');
    assert.equal(now1.json.block.launch, true);
    assert.equal(now1.json.block.items.length, 2);
    assert.equal(now1.json.block.items[0].kind, 'jingle');
    assert.equal(now1.json.block.items[0].url, `${ASSETS}/media/fallback/launch.m4a`);
    assert.equal(now1.json.block.items[0].duration, 4.6);
    assert.equal(now1.json.block.items[1].kind, 'music');
    assert.equal(now1.json.block.items[1].loop, true);
    assert.equal(now1.json.block.items[1].url, `${ASSETS}/media/fallback/loop.m4a`);
    assert.equal(now1.json.block.items[1].duration, 10);
    assert.ok(now1.json.block.offsetSec >= 0 && now1.json.block.offsetSec < now1.json.block.durationSec);

    const status = await call(env, '/api/admin/status', { token: env.ADMIN_TOKEN });
    assert.equal(status.res.status, 200);
    assert.equal(status.json.settings.enabled, true);
    assert.equal(status.json.settings.mode, 'live');
    assert.equal(typeof status.json.settings.startedAt, 'number');
    assert.equal(status.json.state.live, true);
    assert.ok(status.json.queues.futureCount >= 140);
    assert.equal(status.json.queues.capsules.total, 0);
    assert.equal(status.json.manifest.trackCount, 0);
    assert.equal(status.json.config.githubConfigured, true);
    assert.equal(status.json.config.repo, 'jam2807/tochka-zvuchit');
    assert.equal(status.json.lastDispatch.ok, true);
    assert.equal(status.json.lastDispatch.workflow, 'news.yml');
    assert.ok(status.json.events.some((e) => e.message.includes('Эфир запущен')));
    assert.ok(!status.text.includes(env.ADMIN_TOKEN));
    assert.ok(!status.text.includes(env.PIPELINE_TOKEN));
    assert.ok(!status.text.includes(env.GITHUB_TOKEN));

    // Pressing start again while live does not restart or insert another launch.
    const again = await call(env, '/api/admin/start', {
      method: 'POST',
      token: env.ADMIN_TOKEN,
      body: {},
    });
    assert.equal(again.res.status, 200);
    assert.equal(again.json.started, false);
    assert.equal(again.json.alreadyLive, true);
    assert.equal(again.json.launch, null);

    // Stop.
    const stop = await call(env, '/api/admin/stop', { method: 'POST', token: env.ADMIN_TOKEN, body: {} });
    assert.equal(stop.res.status, 200);
    assert.equal(stop.json.live, false);
    const nowOff = await call(env, '/api/now');
    assert.equal(nowOff.json.live, false);
    assert.equal(nowOff.json.mode, 'off');
    assert.equal(nowOff.json.block, null);
    assert.equal(nowOff.json.message, 'Эфир скоро вернётся');

    // Emergency start from off: music only, no launch jingle.
    const em = await call(env, '/api/admin/emergency', {
      method: 'POST',
      token: env.ADMIN_TOKEN,
      body: { enabled: true },
    });
    assert.equal(em.res.status, 200);
    assert.equal(em.json.enabled, true);
    assert.equal(em.json.mode, 'emergency');
    assert.equal(em.json.started, true);
    const nowEm = await call(env, '/api/now');
    assert.equal(nowEm.json.live, true);
    assert.equal(nowEm.json.mode, 'emergency');
    assert.equal(nowEm.json.block.emergency, true);
    assert.equal(nowEm.json.block.launch, false);
    assert.ok(nowEm.json.block.items.length >= 1);
    assert.ok(nowEm.json.block.items.every((it) => it.kind === 'music'));
    const emTotal = nowEm.json.block.items.reduce((s, it) => s + it.duration, 0);
    assert.ok(Math.abs(emTotal - 600) < 0.05, `emergency block total ${emTotal}`);
    assert.equal(nowEm.json.block.items[0].url, `${ASSETS}/media/fallback/loop.m4a`);
    assert.equal(nowEm.json.block.items[0].loop, true);

    // Emergency off returns to the live grid and triggers news.yml.
    const beforeOffDispatch = dispatchCalls.length;
    const emOff = await call(env, '/api/admin/emergency', {
      method: 'POST',
      token: env.ADMIN_TOKEN,
      body: { enabled: false },
    });
    assert.equal(emOff.res.status, 200);
    assert.equal(emOff.json.mode, 'live');
    assert.equal(dispatchCalls.length, beforeOffDispatch + 1);
    assert.equal(dispatchCalls[dispatchCalls.length - 1].body.inputs.reason, 'emergency-off');
    const nowBack = await call(env, '/api/now');
    assert.equal(nowBack.json.mode, 'live');
    assert.notEqual(nowBack.json.block.emergency, true);

    // Rebuild triggers dispatch.
    const rebuild = await call(env, '/api/admin/rebuild', { method: 'POST', token: env.ADMIN_TOKEN, body: {} });
    assert.equal(rebuild.res.status, 200);
    assert.ok(rebuild.json.rebuild.built > 0);
    assert.equal(rebuild.json.dispatch.ok, true);
    assert.equal(dispatchCalls[dispatchCalls.length - 1].body.inputs.reason, 'admin-rebuild');

    // Invalid emergency payload.
    const badEm = await call(env, '/api/admin/emergency', { method: 'POST', token: env.ADMIN_TOKEN, body: {} });
    assert.equal(badEm.res.status, 400);
    assert.equal(badEm.json.error, 'invalid_request');

    // Pipeline: music manifest sync.
    const manifestIn = makeManifest(2);
    manifestIn.tracks.push({
      id: 'bad_track',
      title: 'Плохой путь',
      file: '../evil.m4a',
      duration: 120,
      daypart: 'day',
    });
    const music = await call(env, '/api/pipeline/music', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: { manifest: manifestIn },
    });
    assert.equal(music.res.status, 200);
    assert.equal(music.json.ok, true);
    assert.equal(music.json.manifest.trackCount, 2);
    assert.ok(music.json.rebuild);
    const storedManifest = JSON.parse(
      env.DB.prepare("SELECT value FROM settings WHERE key = 'music_manifest'").first().value,
    );
    assert.equal(storedManifest.tracks.length, 2);
    assert.ok(storedManifest.tracks.every((t) => !t.file.includes('..')));
    const status2 = await call(env, '/api/admin/status', { token: env.ADMIN_TOKEN });
    assert.equal(status2.json.manifest.trackCount, 2);

    // Pipeline: rebuild accepts either token; report writes an event.
    const pipeRebuild = await call(env, '/api/pipeline/rebuild', {
      method: 'POST',
      token: env.ADMIN_TOKEN,
      body: { horizonHours: 2 },
    });
    assert.equal(pipeRebuild.res.status, 200);
    assert.ok(pipeRebuild.json.rebuild.built > 0);
    const report = await call(env, '/api/pipeline/report', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: { source: 'news', level: 'warn', message: 'Тестовое сообщение пайплайна', data: { checked: 20 } },
    });
    assert.equal(report.res.status, 200);
    const ev = env.DB.prepare("SELECT * FROM events WHERE message = 'Тестовое сообщение пайплайна'").first();
    assert.equal(ev.level, 'warn');
    assert.equal(ev.source, 'news');
    const badReport = await call(env, '/api/pipeline/report', {
      method: 'POST',
      token: env.PIPELINE_TOKEN,
      body: { message: '' },
    });
    assert.equal(badReport.res.status, 400);
  });
});

test('music audio: pipeline upload/check, public KV streaming with Range, schedule URLs', async () => {
  const env = createEnv();
  const bytes = Buffer.from(sampleM4a(120000, 3));
  const b64 = bytes.toString('base64');

  assert.equal((await call(env, '/api/pipeline/music/check', { method: 'POST', body: {} })).res.status, 401);
  assert.equal(
    (await call(env, '/api/pipeline/music/upload', { method: 'POST', token: env.ADMIN_TOKEN, body: {} })).res.status,
    401,
  );

  const empty = await call(env, '/api/pipeline/music/check', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: {},
  });
  assert.equal(empty.res.status, 200);
  assert.deepEqual(empty.json.tracks, []);

  const bad = await call(env, '/api/pipeline/music/upload', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: { id: 'bad_track', file: 'bad.m4a', duration: 120, audioBase64: Buffer.alloc(120000, 0).toString('base64') },
  });
  assert.equal(bad.res.status, 400);
  assert.equal(bad.json.error, 'invalid_audio');

  const badId = await call(env, '/api/pipeline/music/upload', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: { id: '../evil', audioBase64: b64 },
  });
  assert.equal(badId.res.status, 400);

  const uploaded = await call(env, '/api/pipeline/music/upload', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: { id: 'ace_day_test', file: 'ace_day_test.m4a', duration: 150.5, audioBase64: b64 },
  });
  assert.equal(uploaded.res.status, 200);
  assert.equal(uploaded.json.ok, true);
  assert.equal(uploaded.json.id, 'ace_day_test');
  assert.equal(uploaded.json.bytes, bytes.length);

  const list = await call(env, '/api/pipeline/music/check', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: {},
  });
  assert.equal(list.res.status, 200);
  assert.equal(list.json.tracks.length, 1);
  assert.equal(list.json.tracks[0].id, 'ace_day_test');
  assert.equal(list.json.tracks[0].size, bytes.length);
  assert.equal(list.json.tracks[0].duration, 150.5);

  // Public streaming: full GET, HEAD, Range and CORS.
  const full = await raw(env, '/api/audio/music/ace_day_test.m4a');
  assert.equal(full.status, 200);
  assert.equal(full.headers.get('Content-Type'), 'audio/mp4');
  assert.equal(full.headers.get('Access-Control-Allow-Origin'), '*');
  assert.equal(full.headers.get('Accept-Ranges'), 'bytes');
  assert.equal(Number(full.headers.get('Content-Length')), bytes.length);
  assert.deepEqual(Buffer.from(await full.arrayBuffer()), bytes);

  const head = await raw(env, '/api/audio/music/ace_day_test.m4a', { method: 'HEAD' });
  assert.equal(head.status, 200);
  assert.equal(Number(head.headers.get('Content-Length')), bytes.length);
  assert.equal((await head.arrayBuffer()).byteLength, 0);

  const part = await raw(env, '/api/audio/music/ace_day_test.m4a', { headers: { Range: 'bytes=10-109' } });
  assert.equal(part.status, 206);
  assert.equal(part.headers.get('Content-Range'), `bytes 10-109/${bytes.length}`);
  assert.equal(Number(part.headers.get('Content-Length')), 100);
  assert.deepEqual(Buffer.from(await part.arrayBuffer()), bytes.subarray(10, 110));

  assert.equal((await raw(env, '/api/audio/music/missing.m4a')).status, 404);
  assert.equal((await call(env, '/api/audio/music/ace_day_test.m4a', { method: 'POST' })).res.status, 405);

  // Once the manifest is published, the schedule points at the KV audio endpoint.
  const manifest = {
    version: 1,
    updatedAt: '2026-12-30T05:00:00Z',
    tracks: [
      {
        id: 'ace_day_test',
        title: 'Тестовый трек',
        file: 'ace_day_test.m4a',
        duration: 150.5,
        daypart: 'day',
        bpm: 110,
      },
    ],
  };
  await setSetting(env.DB, 'enabled', '1', Math.floor(Date.now() / 1000) - 5);
  const sync = await call(env, '/api/pipeline/music', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: { manifest },
  });
  assert.equal(sync.res.status, 200);
  assert.equal(sync.json.manifest.trackCount, 1);
  assert.ok(sync.json.rebuild.built > 0);
  const now = await call(env, '/api/now');
  assert.equal(now.res.status, 200);
  assert.equal(now.json.live, true);
  const musicItems = now.json.block.items.filter((it) => it.kind === 'music');
  assert.ok(musicItems.length >= 1);
  for (const it of musicItems) {
    assert.ok(it.url.startsWith(`${ASSETS}/api/audio/music/ace_day_test.m4a`), it.url);
  }
});

test('fixed-clock schedule: news every 10 minutes, music rotation across segments, archive retention', async () => {
  const env = createEnv({ GITHUB_TOKEN: 'test' });
  // 2026-12-30 07:00:00 in Minsk (UTC+3) = 04:00:00 UTC.
  const base = Date.UTC(2026, 11, 30, 4, 0, 0) / 1000;
  insertCapsule(env.DB, { id: 'dig-1', kind: 'digest', title: 'Дайджест 1', duration: 62.5, createdAt: base + 300 });
  insertCapsule(env.DB, { id: 'dig-2', kind: 'digest', title: 'Дайджест 2', duration: 58, createdAt: base + 200 });
  insertCapsule(env.DB, { id: 'dig-3', kind: 'digest', title: 'Дайджест 3', duration: 65, createdAt: base + 100 });
  insertCapsule(env.DB, { id: 'main-1', kind: 'main', title: 'Главная 1', duration: 44, createdAt: base + 400 });
  insertCapsule(env.DB, { id: 'main-2', kind: 'main', title: 'Главная 2', duration: 47.25, createdAt: base + 150 });
  insertCapsule(env.DB, {
    id: 'stale-dig',
    kind: 'digest',
    title: 'Старый дайджест',
    duration: 60,
    createdAt: base - 8 * 86400,
  });
  await setSetting(env.DB, 'enabled', '1', base + 1);

  const handler = async (url) => {
    if (url === `${ASSETS}/music/manifest.json`) return jsonResponse(makeManifest());
    return notFound();
  };

  await withFetch(handler, async (calls) => {
    const sum1 = await rebuildSchedule(env.DB, env, { now: base + 125, horizonSec: 3600, source: 'test' });
    assert.equal(sum1.built, 7);
    assert.equal(sum1.currentIncluded, true);
    assert.equal(sum1.keptCurrent, false);
    assert.equal(sum1.capsulesAvailable, 6);
    assert.equal(sum1.musicTracks, 14);
    assert.deepEqual(sum1.analysisSlots, [40]);
    assert.ok(calls.some((c) => c.url === `${ASSETS}/music/manifest.json`));

    const seg = (start) => env.DB.prepare('SELECT * FROM segments WHERE id = ?').bind(`seg_${start}`).first();
    const payloadOf = (start) => JSON.parse(seg(start).payload);
    const totalDur = (p) => p.items.reduce((s, i) => s + i.duration, 0);

    const pBase = payloadOf(base);
    assert.equal(pBase.daypart, 'morning');
    assert.equal(pBase.slot, 'digest');
    assert.equal(pBase.items[0].kind, 'speech');
    assert.equal(pBase.items[0].capsuleId, 'dig-1');
    assert.equal(pBase.items[0].url, '/api/audio/capsule/dig-1.m4a');
    assert.equal(pBase.items[0].link, null);

    const allMusicIds = [];
    for (let i = 0; i < 7; i++) {
      const start = base + i * 600;
      const p = payloadOf(start);
      assert.ok(Math.abs(totalDur(p) - 600) < 0.05, `segment ${start} total ${totalDur(p)}`);
      assert.equal(p.items[0].kind, 'speech', `segment ${start} must open with speech`);
      let cursor = 0;
      for (const it of p.items) {
        assert.ok(Math.abs(it.startSec - cursor) < 0.01, `gap before ${it.id}`);
        cursor = it.startSec + it.duration;
      }
      assert.ok(Math.abs(cursor - 600) < 0.05);
      const music = p.items.filter((it) => it.kind === 'music');
      assert.ok(music.length >= 1);
      for (const m of music) {
        assert.ok(m.url.startsWith(`${ASSETS}/api/audio/music/`));
        assert.equal(m.isAi, undefined, 'AI labels removed');
        assert.ok(!String(m.subtitle || '').includes('AI'));
        assert.ok(m.trackId);
        assert.ok(m.artist);
        allMusicIds.push(m.trackId);
      }
      if (i > 0) assert.equal(p.slot === 'music', false, 'no music-only news slots');
    }
    // 7 segments * 3-4 tracks = 21-28 picks; a 14-track library is enough for one cycle without repeats.
    assert.ok(allMusicIds.length > 14);
    // Once a library is exhausted the rotation starts a new round; adjacent picks still differ.
    for (let i = 1; i < allMusicIds.length; i++) assert.notEqual(allMusicIds[i], allMusicIds[i - 1]);

    assert.equal(payloadOf(base + 600).items[0].capsuleId, 'main-1');
    assert.equal(payloadOf(base + 600).slot, 'main');
    assert.equal(payloadOf(base + 1200).items[0].capsuleId, 'main-2');
    assert.equal(payloadOf(base + 1800).items[0].capsuleId, 'dig-2');
    // :40 is reserved for analysis; without analysis capsules it falls back to a main story.
    assert.equal(payloadOf(base + 2400).slot, 'main');
    assert.equal(payloadOf(base + 2400).items[0].capsuleId, 'main-1');
    assert.equal(payloadOf(base + 3000).slot, 'main');
    assert.equal(payloadOf(base + 3000).items[0].capsuleId, 'main-2');
    assert.equal(payloadOf(base + 3600).items[0].capsuleId, 'dig-3');

    // Stale capsule is older than TTL but kept as part of the minimum archive (< 8 per kind).
    assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('stale-dig').first().active, 1);

    // Public state at 07:02:05.
    const nowResp = await buildNowResponse(env.DB, env, base + 125);
    assert.equal(nowResp.live, true);
    assert.equal(nowResp.mode, 'live');
    assert.equal(nowResp.block.id, `seg_${base}`);
    assert.equal(nowResp.block.offsetSec, 125);
    assert.equal(nowResp.block.daypart, 'morning');
    assert.equal(nowResp.block.daypartTitle, 'Утро на Точке Звучит');
    assert.equal(nowResp.block.items[0].capsuleId, 'dig-1');
    const firstMusic = nowResp.block.items.find((it) => it.kind === 'music');
    assert.ok(firstMusic.url.startsWith(`${ASSETS}/api/audio/music/`));
    assert.match(firstMusic.artist, /^Артист \d+$/);

    // Manifest fetched from Worker static assets is cached in D1.
    const cached = env.DB.prepare("SELECT value FROM settings WHERE key = 'music_manifest'").first();
    assert.ok(cached && cached.value.includes('track_0.m4a'));

    // Fresh news arrives while 07:00-07:10 and 07:10-07:20 are already on air.
    insertCapsule(env.DB, { id: 'dig-new', kind: 'digest', title: 'Свежий дайджест', duration: 64, createdAt: base + 900 });
    insertCapsule(env.DB, { id: 'main-new', kind: 'main', title: 'Свежая главная тема', duration: 42, createdAt: base + 950 });
    const beforeBase = seg(base).payload;
    const beforeCur = seg(base + 600).payload;

    const sum2 = await rebuildSchedule(env.DB, env, { now: base + 700, horizonSec: 3600, source: 'test' });
    assert.equal(sum2.keptCurrent, true);
    assert.equal(sum2.built, 6);
    assert.equal(seg(base).payload, beforeBase, '07:00 segment must stay immutable');
    assert.equal(seg(base + 600).payload, beforeCur, '07:10 current segment must stay immutable');
    assert.equal(payloadOf(base + 1200).items[0].capsuleId, 'main-new');
    assert.equal(payloadOf(base + 1800).items[0].capsuleId, 'dig-new');
    assert.equal(payloadOf(base + 2400).items[0].capsuleId, 'main-2');
    assert.equal(payloadOf(base + 3000).items[0].capsuleId, 'main-new');
    assert.equal(payloadOf(base + 3600).items[0].capsuleId, 'dig-2');
    assert.equal(payloadOf(base + 4200).items[0].capsuleId, 'main-1');

    // Even after 8 days the last kept capsules continue opening every ten-minute block.
    const later = base + 8 * 86400;
    const sum3 = await rebuildSchedule(env.DB, env, { now: later, horizonSec: 600, source: 'test' });
    assert.ok(sum3.capsulesAvailable > 0);
    const rows = env.DB.prepare('SELECT payload FROM segments WHERE starts_at >= ?').bind(later).all();
    assert.ok(rows.results.length >= 1);
    for (const r of rows.results) {
      const p = JSON.parse(r.payload);
      assert.equal(p.items[0].kind, 'speech');
    }
  });
});

test('capsule retention: last 8 per kind stay active, older than 7 days beyond that are retired', async () => {
  const env = createEnv();
  const now = 1798700000;
  for (let i = 0; i < 10; i++) {
    insertCapsule(env.DB, { id: `old-dig-${i}`, kind: 'digest', title: `Старый дайджест ${i}`, duration: 50, createdAt: now - 8 * 86400 + i * 10 });
    insertCapsule(env.DB, { id: `old-main-${i}`, kind: 'main', title: `Старая тема ${i}`, duration: 20, createdAt: now - 8 * 86400 + i * 10 });
  }
  insertCapsule(env.DB, { id: 'fresh-dig', kind: 'digest', title: 'Свежий дайджест', duration: 50, createdAt: now - 60 });
  await withFetch(notFound, async () => {
    await rebuildSchedule(env.DB, env, { now, horizonSec: 600, source: 'test' });
  });
  const activeDig = env.DB.prepare("SELECT COUNT(*) AS n FROM capsules WHERE active = 1 AND kind = 'digest'").first().n;
  const activeMain = env.DB.prepare("SELECT COUNT(*) AS n FROM capsules WHERE active = 1 AND kind = 'main'").first().n;
  // digest: fresh stays + 8 newest expired = 9; main: 8 newest expired.
  assert.equal(activeDig, 9);
  assert.equal(activeMain, 8);
  assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('old-dig-0').first().active, 0);
  assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('old-dig-1').first().active, 0);
  assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('old-dig-2').first().active, 1);
  assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('old-main-0').first().active, 0);
  assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('old-main-1').first().active, 0);
  assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('old-main-2').first().active, 1);
});

test('analysis capsule: ingest does not mark sources seen, admin settings switch format/frequency, credits expose licenses', async () => {
  const env = createEnv();
  const base = Date.UTC(2026, 11, 30, 4, 0, 0) / 1000;
  await setSetting(env.DB, 'enabled', '1', base + 5);
  const audio = sampleM4a(12000, 11);
  const srcLink = 'https://tochka.by/articles/economics/test-analysis/';

  // Unauthorized admin settings request is rejected.
  assert.equal((await call(env, '/api/admin/analysis', { method: 'POST', body: { frequency: 'off' } })).res.status, 401);

  const ingestNews = await call(env, '/api/pipeline/ingest', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: {
      capsules: [
        {
          id: 'main_news_1',
          kind: 'main',
          title: 'Главная тема',
          text: 'Заголовок. Первое предложение. Подробнее — на портале Точка.бай.',
          duration: 25,
          audioBase64: Buffer.from(audio).toString('base64'),
          sources: [{ guid: srcLink, title: 'Тема', link: srcLink }],
        },
      ],
    },
  });
  assert.equal(ingestNews.res.status, 200);

  const ingestAnalysis = await call(env, '/api/pipeline/ingest', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: {
      capsules: [
        {
          id: 'analysis_1',
          kind: 'analysis',
          title: 'Разбор: почему это важно',
          text: 'A: Что произошло? B: В источнике говорится о важных изменениях. Подробнее — на портале Точка.бай.',
          rubric: 'Разбор',
          duration: 48,
          voice: 'silero:aidar+silero:baya',
          audioBase64: Buffer.from(audio).toString('base64'),
          link: srcLink,
          sources: [{ guid: srcLink, title: 'Тема', link: srcLink }],
        },
      ],
    },
  });
  assert.equal(ingestAnalysis.res.status, 200);
  assert.equal(ingestAnalysis.json.stored[0].kind, 'analysis');

  // Analysis sources are not marked as seen, while the news capsule sources are.
  const check = await call(env, '/api/pipeline/check', { method: 'POST', token: env.PIPELINE_TOKEN, body: { guids: [srcLink] } });
  assert.deepEqual(check.json.new, []);
  assert.equal(check.json.recentAnalysis.length, 1);
  assert.equal(check.json.recentAnalysis[0].id, 'analysis_1');
  assert.equal(check.json.config.analysis.format, 'dialogue');
  assert.equal(check.json.config.analysis.frequency, 'hourly');
  assert.deepEqual(check.json.config.analysis.slots, [40]);

  // Analysis-only source remains new for the news pipeline.
  const onlyAnalysisLink = 'https://tochka.by/articles/life/analysis-only/';
  const ingest2 = await call(env, '/api/pipeline/ingest', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: {
      capsules: [
        {
          id: 'analysis_2',
          kind: 'analysis',
          title: 'Разбор: второй',
          text: 'A: Тема. B: Подробности по источнику.',
          duration: 40,
          audioBase64: Buffer.from(audio).toString('base64'),
          sources: [{ guid: onlyAnalysisLink, title: 'Второй', link: onlyAnalysisLink }],
        },
      ],
    },
  });
  assert.equal(ingest2.res.status, 200);
  const check2 = await call(env, '/api/pipeline/check', { method: 'POST', token: env.PIPELINE_TOKEN, body: { guids: [onlyAnalysisLink] } });
  assert.deepEqual(check2.json.new, [onlyAnalysisLink]);

  // Admin switches analysis to monologue twice an hour.
  const setRes = await call(env, '/api/admin/analysis', {
    method: 'POST',
    token: env.ADMIN_TOKEN,
    body: { format: 'monologue', frequency: 'twice', dispatch: false },
  });
  assert.equal(setRes.res.status, 200);
  assert.equal(setRes.json.analysis.format, 'monologue');
  assert.equal(setRes.json.analysis.frequency, 'twice');
  assert.deepEqual(setRes.json.analysis.slots, [20, 50]);
  assert.equal(setRes.json.dispatch, null);
  const status = await call(env, '/api/admin/status', { token: env.ADMIN_TOKEN });
  assert.equal(status.json.settings.analysis.format, 'monologue');
  assert.equal(status.json.settings.analysis.frequency, 'twice');
  assert.equal(status.json.queues.capsules.analysis, 2);
  const analysisRecent = status.json.queues.capsules.recent.find((c) => c.kind === 'analysis');
  assert.ok(analysisRecent && analysisRecent.text.includes('Что произошло'));

  // Rebuild puts analysis capsules into :20/:50 and never repeats adjacent analysis.
  await withFetch(notFound, async () => {
    await rebuildSchedule(env.DB, env, { now: base, horizonSec: 3600, source: 'test' });
  });
  const row20 = env.DB.prepare('SELECT payload FROM segments WHERE id = ?').bind(`seg_${base + 1200}`).first();
  const row50 = env.DB.prepare('SELECT payload FROM segments WHERE id = ?').bind(`seg_${base + 3000}`).first();
  const p20 = JSON.parse(row20.payload);
  const p50 = JSON.parse(row50.payload);
  assert.equal(p20.slot, 'analysis');
  assert.equal(p20.items[0].capsuleKind, 'analysis');
  assert.equal(p50.slot, 'analysis');
  assert.equal(p50.items[0].capsuleKind, 'analysis');
  assert.notEqual(p20.items[0].capsuleId, p50.items[0].capsuleId);
  assert.ok(p20.items[0].subtitle.includes('ИИ'));

  // Invalid values are rejected.
  const bad = await call(env, '/api/admin/analysis', { method: 'POST', token: env.ADMIN_TOKEN, body: { frequency: 'always' } });
  assert.equal(bad.res.status, 400);

  // Credits endpoint lists licensed tracks with attribution fields.
  const manifest = makeManifest(3);
  const pub = await call(env, '/api/pipeline/music', { method: 'POST', token: env.PIPELINE_TOKEN, body: { manifest } });
  assert.equal(pub.res.status, 200);
  const credits = await call(env, '/api/credits');
  assert.equal(credits.res.status, 200);
  assert.equal(credits.json.tracks.length, 3);
  assert.equal(credits.json.tracks[0].artist, 'Артист 0');
  assert.equal(credits.json.tracks[0].license, 'CC BY 4.0');
  assert.equal(credits.json.tracks[0].licenseUrl, 'https://creativecommons.org/licenses/by/4.0/');
  assert.ok(credits.json.licenses.speech.includes('Silero'));
  assert.ok(credits.json.licenses.analysis.includes('ИИ'));
});

test('pipeline article proxy respects allowlist and llm proxy requires AI binding', async () => {
  const env = createEnv();
  assert.equal(
    (await call(env, '/api/pipeline/article', { method: 'POST', body: { url: 'https://tochka.by/articles/economics/x/' } })).res.status,
    401,
  );
  const auth = { method: 'POST', token: env.PIPELINE_TOKEN };
  // Only tochka.by/articles/... over https is allowed (no arbitrary SSRF targets).
  for (const url of ['https://example.com/articles/x/', 'http://tochka.by/articles/x/', 'https://tochka.by/search/?q=1', 'not-a-url']) {
    const bad = await call(env, '/api/pipeline/article', { ...auth, body: { url } });
    assert.equal(bad.res.status, 400, url);
  }
  await withFetch(async (url) => {
    assert.equal(url, 'https://tochka.by/articles/economics/x/');
    return new Response('<html><body><p>Текст статьи</p></body></html>', { status: 200, headers: { 'Content-Type': 'text/html' } });
  }, async () => {
    const good = await call(env, '/api/pipeline/article', { ...auth, body: { url: 'https://tochka.by/articles/economics/x/' } });
    assert.equal(good.res.status, 200);
    assert.equal(good.json.ok, true);
    assert.ok(good.json.html.includes('Текст статьи'));
    assert.ok(good.json.bytes > 20);
  });
  // Without AI binding the LLM proxy fails cleanly with 503.
  const noAi = await call(env, '/api/pipeline/llm', { ...auth, body: { system: 's', user: 'u' } });
  assert.equal(noAi.res.status, 503);
  assert.equal(noAi.json.error, 'ai_unavailable');
  // With a mock AI binding it returns the generated content.
  const env2 = createEnv({
    AI: {
      async run(model, payload) {
        assert.equal(model, '@cf/meta/llama-3.3-70b-instruct-fp8-fast');
        assert.equal(payload.messages[0].role, 'system');
        return { response: '{"title":"ok"}' };
      },
    },
  });
  const llm = await call(env2, '/api/pipeline/llm', { ...auth, body: { system: 's', user: 'u' } });
  assert.equal(llm.res.status, 200);
  assert.equal(llm.json.content, '{"title":"ok"}');
  assert.equal(llm.json.model, '@cf/meta/llama-3.3-70b-instruct-fp8-fast');
});

function insertSpeechSegment(db, { id, startsAt, endsAt, slot, capsuleId, capsuleKind, title }) {
  const payload = {
    version: 1,
    daypart: 'day',
    slot,
    items: [
      {
        id: `c_${capsuleId}`,
        kind: 'speech',
        capsuleId,
        capsuleKind,
        title: title || `Капсула ${capsuleId}`,
        duration: 20,
        startSec: 0,
      },
    ],
  };
  db.prepare(
    `INSERT INTO segments (id, starts_at, ends_at, kind, payload, built_at, built_by)
     VALUES (?, ?, ?, 'regular', ?, ?, 'test')`,
  )
    .bind(id, startsAt, endsAt, JSON.stringify(payload), startsAt)
    .run();
}

test('admin listening room: archive, 72h aired mapping, future slots and full waiting queue', async () => {
  const env = createEnv();
  const now = Math.floor(Date.now() / 1000);
  const longVoice = 'edge:ru-RU-DmitryNeural+edge:en-US-AvaMultilingualNeural';
  assert.ok(longVoice.length > 40 && longVoice.length <= 120);

  insertCapsule(env.DB, {
    id: 'main_aired',
    kind: 'main',
    title: 'Музей получил работы скульптора',
    text: 'A: Музей получил работы.\nB: Подарок передали в канун праздника.\nA: Подробнее — на портале Точка.бай.',
    rubric: 'Культура',
    voice: longVoice,
    duration: 24,
    createdAt: now - 2000,
    link: 'https://tochka.by/articles/life/museum/',
    sources: [{ guid: 'g1', title: 'Музей', link: 'https://tochka.by/articles/life/museum/' }],
  });
  insertCapsule(env.DB, {
    id: 'main_queued',
    kind: 'main',
    title: 'Банки ждут перемены',
    text: 'A: Банки ждут перемены.\nB: Новые правила вступят в силу.',
    rubric: 'Деньги',
    voice: longVoice,
    duration: 22,
    createdAt: now - 1500,
  });
  insertCapsule(env.DB, {
    id: 'digest_queued',
    kind: 'digest',
    title: 'Дайджест: три темы дня',
    text: 'Три темы дня. Подробнее — на портале Точка.бай.',
    rubric: 'Дайджест',
    voice: 'edge:ru-RU-DmitryNeural',
    duration: 35,
    createdAt: now - 1400,
  });
  insertCapsule(env.DB, {
    id: 'main_waiting',
    kind: 'main',
    title: 'Новая тема в запасе',
    text: 'A: Новая тема в запасе.\nB: Она выйдет после расписания.',
    rubric: 'Общество',
    voice: longVoice,
    duration: 19,
    createdAt: now - 100,
  });
  insertCapsule(env.DB, {
    id: 'analysis_waiting',
    kind: 'analysis',
    title: 'Разбор: что изменится',
    text: 'A: Что изменится?\nB: Обсудим по материалам портала.',
    rubric: 'Разбор',
    voice: longVoice,
    duration: 60,
    createdAt: now - 200,
  });
  insertCapsule(env.DB, {
    id: 'old_inactive',
    kind: 'main',
    title: 'Старая капсула из архива',
    text: 'A: Старая капсула.\nB: Давно не в эфире.',
    rubric: 'Архив',
    voice: 'silero:baya',
    duration: 18,
    createdAt: now - 90 * 3600,
    active: 0,
  });
  await env.CAPSULES.put('capsule:main_waiting', sampleM4a(9000, 3), { metadata: { contentType: 'audio/mp4' } });

  // Aired segment inside the 72h window, future scheduled slots.
  insertSpeechSegment(env.DB, {
    id: 'seg_past',
    startsAt: now - 1500,
    endsAt: now - 900,
    slot: 'main',
    capsuleId: 'main_aired',
    capsuleKind: 'main',
    title: 'Музей получил работы скульптора',
  });
  insertSpeechSegment(env.DB, {
    id: 'seg_future_1',
    startsAt: now + 600,
    endsAt: now + 1200,
    slot: 'main',
    capsuleId: 'main_queued',
    capsuleKind: 'main',
    title: 'Банки ждут перемены',
  });
  insertSpeechSegment(env.DB, {
    id: 'seg_future_2',
    startsAt: now + 1200,
    endsAt: now + 1800,
    slot: 'digest',
    capsuleId: 'digest_queued',
    capsuleKind: 'digest',
    title: 'Дайджест: три темы дня',
  });

  // Admin token is required.
  assert.equal((await call(env, '/api/admin/capsules?view=archive')).res.status, 401);

  const archive = await call(env, '/api/admin/capsules?view=archive', { token: env.ADMIN_TOKEN });
  assert.equal(archive.res.status, 200);
  assert.equal(archive.json.view, 'archive');
  assert.equal(archive.json.total, 6);
  const byId = Object.fromEntries(archive.json.items.map((i) => [i.id, i]));
  assert.equal(byId.main_aired.status, 'aired');
  assert.equal(byId.main_aired.airedAt, now - 1500);
  assert.equal(byId.main_queued.status, 'queued');
  assert.equal(byId.main_queued.futureAt, now + 600);
  assert.equal(byId.digest_queued.status, 'queued');
  assert.equal(byId.main_waiting.status, 'waiting');
  assert.equal(byId.analysis_waiting.status, 'waiting');
  assert.equal(byId.old_inactive.status, 'archived');
  // Transcripts and long edge voices are returned for all capsule kinds.
  assert.ok(byId.main_aired.text.includes('\nB:'));
  assert.equal(byId.main_aired.voice, longVoice);
  assert.equal(byId.main_aired.audioUrl, '/api/audio/capsule/main_aired.m4a');
  assert.equal(byId.main_aired.sources.length, 1);

  // Filters: kind, Cyrillic text search, period, pagination.
  const filtered = await call(env, '/api/admin/capsules?view=archive&kind=main&q=' + encodeURIComponent('банки') + '&period=24', {
    token: env.ADMIN_TOKEN,
  });
  assert.equal(filtered.json.total, 1);
  assert.equal(filtered.json.items[0].id, 'main_queued');

  const period = await call(env, '/api/admin/capsules?view=archive&period=24', { token: env.ADMIN_TOKEN });
  assert.ok(!period.json.items.some((i) => i.id === 'old_inactive'), 'старая капсула вне 24 часов');

  const page1 = await call(env, '/api/admin/capsules?view=archive&limit=2&offset=0', { token: env.ADMIN_TOKEN });
  assert.equal(page1.json.items.length, 2);
  assert.equal(page1.json.total, 6);
  assert.equal(page1.json.hasMore, true);
  const page2 = await call(env, '/api/admin/capsules?view=archive&limit=2&offset=2', { token: env.ADMIN_TOKEN });
  assert.equal(page2.json.items.length, 2);
  assert.notEqual(page1.json.items[0].id, page2.json.items[0].id);

  // Audio of an inactive/archived or waiting capsule is still streamed from KV.
  const audio = await raw(env, '/api/audio/capsule/main_waiting.m4a');
  assert.equal(audio.status, 200);
  assert.equal(audio.headers.get('Content-Type'), 'audio/mp4');
  assert.equal((await raw(env, '/api/audio/capsule/unknown.m4a')).status, 404);

  // Upcoming: scheduled slots + the entire active stock still waiting.
  const upcoming = await call(env, '/api/admin/capsules?view=upcoming', { token: env.ADMIN_TOKEN });
  assert.equal(upcoming.res.status, 200);
  assert.equal(upcoming.json.view, 'upcoming');
  assert.equal(upcoming.json.scheduledTotal, 2);
  assert.deepEqual(upcoming.json.scheduled.map((s) => s.id), ['main_queued', 'digest_queued']);
  assert.equal(upcoming.json.scheduled[0].startsAt, now + 600);
  assert.equal(upcoming.json.scheduled[0].endsAt, now + 1200);
  assert.ok(upcoming.json.scheduled[0].slotLabel);
  assert.equal(upcoming.json.scheduled[1].slotLabel, 'Дайджест');
  // В активном запасе — все активные капсулы вне расписания: и новые, и уже звучавшие ранее.
  assert.equal(upcoming.json.queueTotal, 3);
  assert.deepEqual(upcoming.json.waiting.map((w) => w.id), ['main_waiting', 'analysis_waiting', 'main_aired']);
  assert.equal(upcoming.json.waiting[0].position, 1);
  assert.equal(upcoming.json.waiting[1].position, 2);
  assert.ok(Number.isFinite(upcoming.json.waiting[0].estimatedAt), 'оценка времени для главной темы');
  assert.ok(Number.isFinite(upcoming.json.waiting[1].estimatedAt), 'оценка времени для разбора');
  assert.ok(Number.isFinite(upcoming.json.waiting[2].estimatedAt), 'оценка времени для уже звучавшей темы');
  assert.equal(upcoming.json.waiting[0].audioUrl, '/api/audio/capsule/main_waiting.m4a');
  // Inactive capsules are not part of the active waiting stock.
  assert.ok(!upcoming.json.waiting.some((w) => w.id === 'old_inactive'));

  // Newest waiting item is estimated earlier than the next one of the same kind only when slots differ:
  // check the analysis estimate falls on a :40 Minsk slot.
  const minskMinute = Math.floor((upcoming.json.waiting[1].estimatedAt + 3 * 3600) / 60) % 60;
  assert.equal(minskMinute, 40);
});

test('pipeline ingest keeps multiline transcripts and accepts long edge dialogue voice ids', async () => {
  const env = createEnv();
  const longVoice = 'edge:ru-RU-DmitryNeural+edge:en-US-AvaMultilingualNeural';
  const text = 'A: Первая реплика ведущего.\nB: Вторая реплика соведущей.\nA: Подробнее — на портале Точка.бай.';
  const res = await call(env, '/api/pipeline/ingest', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: {
      capsules: [
        {
          id: 'main_edge_1',
          kind: 'main',
          title: 'Диалог на новых голосах',
          text,
          rubric: 'Общество',
          voice: longVoice,
          duration: 26,
          audioBase64: Buffer.from(sampleM4a(9000, 5)).toString('base64'),
        },
      ],
    },
  });
  assert.equal(res.res.status, 200);
  const row = env.DB.prepare('SELECT text, voice FROM capsules WHERE id = ?').bind('main_edge_1').first();
  assert.equal(row.text, text);
  assert.ok(row.text.includes('\nB:'));
  assert.equal(row.voice, longVoice);
});

test('voice lab: admin preview dispatch, validation, pipeline result upload and audio streaming', async () => {
  const env = createEnv({ GITHUB_TOKEN: 'test-github-token' });
  const posts = [];
  const handler = async (url, init) => {
    posts.push({ url, init });
    return new Response(null, { status: 204 });
  };

  assert.equal((await call(env, '/api/admin/voice-preview', { method: 'POST', body: { mode: 'single', text: 'Текст пробы' } })).res.status, 401);

  // Invalid requests never reach GitHub.
  const badBodies = [
    { mode: 'choir', text: 'Текст пробы для лаборатории.' },
    { mode: 'single', text: 'Ок' },
    { mode: 'single', text: 'Текст пробы для лаборатории.', voiceA: 'aidar' },
    { mode: 'single', text: 'Текст пробы для лаборатории.', rate: 'быстро' },
    { mode: 'dialogue', text: 'Одна строка без второй реплики.' },
    { mode: 'dialogue', text: 'A: Первая реплика.\nA: Вторая реплика.' },
  ];
  await withFetch(handler, async () => {
    for (const body of badBodies) {
      const r = await call(env, '/api/admin/voice-preview', { method: 'POST', token: env.ADMIN_TOKEN, body });
      assert.equal(r.res.status, 400, JSON.stringify(body));
    }
    assert.equal(posts.length, 0);
  });

  let previewId = '';
  await withFetch(handler, async () => {
    const res = await call(env, '/api/admin/voice-preview', {
      method: 'POST',
      token: env.ADMIN_TOKEN,
      body: {
        mode: 'single',
        text: 'В 2027 году в Минске откроют новый центр. Подробнее — на портале Точка.бай.',
        voiceA: 'ru-RU-SvetlanaNeural',
        voiceB: 'en-US-AvaMultilingualNeural',
        rate: '0%',
        pitch: '-3',
      },
    });
    assert.equal(res.res.status, 202);
    previewId = res.json.id;
    assert.match(previewId, /^pv_[a-z0-9]{16}$/);
    assert.equal(res.json.status, 'queued');
  });
  assert.equal(posts.length, 1);
  assert.match(posts[0].url, /\/actions\/workflows\/voice-preview\.yml\/dispatches$/);
  const ghBody = JSON.parse(posts[0].init.body);
  assert.equal(ghBody.ref, 'main');
  assert.equal(ghBody.inputs.preview_id, previewId);
  assert.equal(ghBody.inputs.mode, 'single');
  assert.equal(ghBody.inputs.voice_a, 'ru-RU-SvetlanaNeural');
  assert.equal(ghBody.inputs.rate, '+0%');
  assert.equal(ghBody.inputs.pitch, '-3Hz');
  const sentPayload = JSON.parse(ghBody.inputs.payload);
  assert.ok(sentPayload.text.includes('В 2027 году'));
  assert.equal(posts[0].init.headers.Authorization, 'Bearer test-github-token');

  // Status while queued: no audio yet.
  const queued = await call(env, `/api/admin/voice-preview/${previewId}`, { token: env.ADMIN_TOKEN });
  assert.equal(queued.res.status, 200);
  assert.equal(queued.json.status, 'queued');
  assert.equal(queued.json.audioUrl, null);
  assert.equal((await call(env, '/api/admin/voice-preview/pv_unknown0001', { token: env.ADMIN_TOKEN })).res.status, 404);
  assert.equal((await call(env, `/api/admin/voice-preview/${previewId}`)).res.status, 401);

  // Pipeline cannot upload without its token; bad id/status rejected.
  const doneBody = {
    id: previewId,
    status: 'done',
    audioBase64: 'data:audio/mp4;base64,' + Buffer.from(sampleM4a(4000, 9)).toString('base64'),
    duration: 1.8,
    voice: 'edge:ru-RU-SvetlanaNeural',
    engine: 'edge',
    mode: 'single',
    rate: '+0%',
    pitch: '-3Hz',
  };
  assert.equal((await call(env, '/api/pipeline/voice-preview', { method: 'POST', body: doneBody })).res.status, 401);
  assert.equal(
    (await call(env, '/api/pipeline/voice-preview', { method: 'POST', token: env.PIPELINE_TOKEN, body: { ...doneBody, id: 'bad' } })).res.status,
    400,
  );
  assert.equal(
    (await call(env, '/api/pipeline/voice-preview', { method: 'POST', token: env.PIPELINE_TOKEN, body: { ...doneBody, status: 'weird' } })).res.status,
    400,
  );
  const uploaded = await call(env, '/api/pipeline/voice-preview', { method: 'POST', token: env.PIPELINE_TOKEN, body: doneBody });
  assert.equal(uploaded.res.status, 200);
  assert.equal(uploaded.json.status, 'done');

  const ready = await call(env, `/api/admin/voice-preview/${previewId}`, { token: env.ADMIN_TOKEN });
  assert.equal(ready.json.status, 'done');
  assert.equal(ready.json.audioUrl, `/api/audio/preview/${previewId}.m4a`);
  assert.equal(ready.json.voice, 'edge:ru-RU-SvetlanaNeural');
  assert.equal(ready.json.engine, 'edge');
  assert.equal(ready.json.duration, 1.8);

  const audio = await raw(env, `/api/audio/preview/${previewId}.m4a`);
  assert.equal(audio.status, 200);
  assert.equal(audio.headers.get('Content-Type'), 'audio/mp4');
  assert.equal(audio.headers.get('Cache-Control'), 'private, no-store');
  assert.equal((await audio.arrayBuffer()).byteLength, 4000);
  const ranged = await raw(env, `/api/audio/preview/${previewId}.m4a`, { headers: { Range: 'bytes=0-99' } });
  assert.equal(ranged.status, 206);
  assert.equal((await ranged.arrayBuffer()).byteLength, 100);

  // Dialogue preview: lines are parsed into A/B turns for the workflow.
  posts.length = 0;
  let dialogueId = '';
  await withFetch(handler, async () => {
    const res = await call(env, '/api/admin/voice-preview', {
      method: 'POST',
      token: env.ADMIN_TOKEN,
      body: {
        mode: 'dialogue',
        text: 'A: Первая реплика ведущего.\nВторая реплика без метки.\nA: Третья реплика ведущего.',
        voiceA: 'ru-RU-DmitryNeural',
        voiceB: 'en-US-AvaMultilingualNeural',
        rate: '-4%',
        pitch: '-3Hz',
      },
    });
    assert.equal(res.res.status, 202);
    dialogueId = res.json.id;
  });
  const dialogueInputs = JSON.parse(posts[0].init.body).inputs;
  assert.equal(dialogueInputs.mode, 'dialogue');
  assert.deepEqual(JSON.parse(dialogueInputs.payload).turns, [
    { speaker: 'A', text: 'Первая реплика ведущего.' },
    { speaker: 'B', text: 'Вторая реплика без метки.' },
    { speaker: 'A', text: 'Третья реплика ведущего.' },
  ]);

  // Workflow error result is shown in status.
  const errRes = await call(env, '/api/pipeline/voice-preview', {
    method: 'POST',
    token: env.PIPELINE_TOKEN,
    body: { id: dialogueId, status: 'error', message: 'edge-tts: connection closed' },
  });
  assert.equal(errRes.res.status, 200);
  const failed = await call(env, `/api/admin/voice-preview/${dialogueId}`, { token: env.ADMIN_TOKEN });
  assert.equal(failed.json.status, 'error');
  assert.equal(failed.json.message, 'edge-tts: connection closed');
  assert.equal(failed.json.audioUrl, null);

  // Without GITHUB_TOKEN the dispatch fails cleanly and does not leave a stale preview.
  const envNoGh = createEnv();
  await withFetch(async () => new Response('Конфигурация', { status: 500 }), async () => {
    const noGh = await call(envNoGh, '/api/admin/voice-preview', {
      method: 'POST',
      token: envNoGh.ADMIN_TOKEN,
      body: { mode: 'single', text: 'Текст пробы для лаборатории.' },
    });
    assert.equal(noGh.res.status, 503);
    assert.equal(noGh.json.error, 'dispatch_failed');
  });
  const kvKeys = [...envNoGh.CAPSULES.map.keys()].filter((k) => k.startsWith('preview:'));
  assert.equal(kvKeys.length, 0, 'неудачный dispatch не оставляет запись пробы');
});
