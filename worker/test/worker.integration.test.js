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
      subtitle: 'Тестовый блок',
      file: `track_${i}.m4a`,
      duration: 130 + (i % 5) * 10,
      bpm: 100 + i,
      daypart: DAYPARTS[i % DAYPARTS.length],
      genres: ['indie electronic'],
      energy: 0.7,
      lufs: -16,
      generatedAt: '2026-12-30T00:00:00Z',
      source: 'ACE-Step 1.5',
      license: 'AI-generated (ACE-Step 1.5, MIT)',
      prompt: 'Instrumental test groove',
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

test('fixed-clock schedule: started segments stay immutable, fresh news enters upcoming windows, 72h expiry', async () => {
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
    createdAt: base - 73 * 3600,
  });
  insertCapsule(env.DB, {
    id: 'stale-main',
    kind: 'main',
    title: 'Старая главная тема',
    duration: 45,
    createdAt: base - 73 * 3600,
  });
  await setSetting(env.DB, 'enabled', '1', base + 1);

  const fetchCalls = [];
  const handler = async (url) => {
    if (url === `${ASSETS}/music/manifest.json`) return jsonResponse(makeManifest());
    return notFound();
  };

  await withFetch(handler, async (calls) => {
    const sum1 = await rebuildSchedule(env.DB, env, { now: base + 125, horizonSec: 3600, source: 'test' });
    assert.equal(sum1.built, 7);
    assert.equal(sum1.currentIncluded, true);
    assert.equal(sum1.keptCurrent, false);
    assert.equal(sum1.capsulesAvailable, 5);
    assert.equal(sum1.musicTracks, 14);
    assert.ok(calls.some((c) => c.url === `${ASSETS}/music/manifest.json`));
    fetchCalls.push(...calls);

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

    for (let i = 0; i < 7; i++) {
      const start = base + i * 600;
      const p = payloadOf(start);
      assert.ok(Math.abs(totalDur(p) - 600) < 0.05, `segment ${start} total ${totalDur(p)}`);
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
        assert.equal(m.isAi, true);
      }
    }

    assert.equal(payloadOf(base + 600).items[0].capsuleId, 'main-1');
    assert.equal(payloadOf(base + 1200).slot, 'music');
    assert.ok(payloadOf(base + 1200).items.every((it) => it.kind === 'music'));
    assert.equal(payloadOf(base + 1800).items[0].capsuleId, 'dig-2');
    assert.equal(payloadOf(base + 2400).items[0].capsuleId, 'main-2');
    assert.equal(payloadOf(base + 3000).slot, 'music');
    assert.equal(payloadOf(base + 3600).items[0].capsuleId, 'dig-3');

    // Stale capsules were deactivated.
    assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('stale-dig').first().active, 0);
    assert.equal(env.DB.prepare('SELECT active FROM capsules WHERE id = ?').bind('stale-main').first().active, 0);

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

    // Manifest fetched from Pages is cached in D1.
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
    assert.equal(payloadOf(base + 1200).slot, 'music');
    assert.equal(payloadOf(base + 1800).items[0].capsuleId, 'dig-new');
    assert.equal(payloadOf(base + 2400).items[0].capsuleId, 'main-new');
    assert.equal(payloadOf(base + 3000).slot, 'music');
    assert.equal(payloadOf(base + 3600).items[0].capsuleId, 'dig-2');
    assert.equal(payloadOf(base + 4200).items[0].capsuleId, 'main-2');

    // After 72 hours all capsules expire; future segments become music-only.
    const later = base + 75 * 3600;
    const sum3 = await rebuildSchedule(env.DB, env, { now: later, horizonSec: 600, source: 'test' });
    assert.equal(sum3.capsulesAvailable, 0);
    const activeCount = env.DB.prepare('SELECT COUNT(*) AS n FROM capsules WHERE active = 1').first();
    assert.equal(activeCount.n, 0);
    const rows = env.DB.prepare('SELECT payload FROM segments WHERE starts_at >= ?').bind(later).all();
    assert.ok(rows.results.length >= 1);
    for (const r of rows.results) {
      const p = JSON.parse(r.payload);
      assert.ok(p.items.every((it) => it.kind !== 'speech'));
    }
  });
});
