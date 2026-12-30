#!/usr/bin/env node
// Проверяет статические fallback-аудио и контракт музыкального манифеста.
// Аудио лицензионных треков живёт в KV Worker и в Git не коммитится.
import { existsSync, readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PUBLIC = resolve(ROOT, 'public');

const EXPECTED = {
  'media/fallback/launch.m4a': 4.6,
  'media/fallback/loop.m4a': 20.0,
};
const TOLERANCE = 0.25;
let failed = 0;
const ok = (msg) => console.log('  ok  ' + msg);
const fail = (msg) => {
  console.error(' FAIL ' + msg);
  failed++;
};

function probeDuration(file) {
  const out = execFileSync(
    'ffprobe',
    ['-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', file],
    { encoding: 'utf8' },
  ).trim();
  const n = Number(out);
  if (!Number.isFinite(n)) throw new Error('ffprobe вернул не число: ' + out);
  return n;
}

function isM4a(file) {
  const buf = readFileSync(file).subarray(0, 12);
  return buf.length >= 8 && buf.subarray(4, 8).toString('ascii') === 'ftyp';
}

console.log('Проверка fallback-аудио:');
for (const [rel, expected] of Object.entries(EXPECTED)) {
  const file = resolve(PUBLIC, rel);
  if (!existsSync(file)) {
    fail(`${rel}: файл отсутствует`);
    continue;
  }
  if (!isM4a(file)) {
    fail(`${rel}: нет ftyp-заголовка M4A`);
    continue;
  }
  let dur;
  try {
    dur = probeDuration(file);
  } catch (e) {
    fail(`${rel}: не удалось выполнить ffprobe (${e.message.split('\n')[0]})`);
    continue;
  }
  if (Math.abs(dur - expected) > TOLERANCE) {
    fail(`${rel}: длительность ${dur.toFixed(2)} с, ожидалось ${expected} ± ${TOLERANCE}`);
  } else {
    ok(`${rel}: ${dur.toFixed(2)} с`);
  }
}

const SAFE_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$/;
const SAFE_FILE_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.m4a$/i;
const CC_LICENSE_RE = /creativecommons\.org\/(licenses\/by\/\d\.\d|publicdomain\/zero\/1\.0)\/?$/;

function isAllowedLicenseUrl(url) {
  return typeof url === 'string' && CC_LICENSE_RE.test(url.trim());
}

console.log('Проверка музыкального манифеста:');
const manifestPath = resolve(PUBLIC, 'music/manifest.json');
let manifest = null;
if (!existsSync(manifestPath)) {
  fail('public/music/manifest.json отсутствует');
} else {
  try {
    manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
    if (!Array.isArray(manifest.tracks)) throw new Error('нет массива tracks');
    ok(`manifest.json: треков ${manifest.tracks.length}`);
  } catch (e) {
    fail('manifest.json: ' + e.message);
    manifest = null;
  }
}

if (manifest) {
  const ids = new Set();
  const files = new Set();
  const artists = new Map();
  let totalSec = 0;
  let ccBy = 0;
  let cc0 = 0;
  for (const t of manifest.tracks) {
    if (!t || !t.id || !t.file) {
      fail('трек без id/file');
      continue;
    }
    if (!SAFE_ID_RE.test(String(t.id))) fail(`${t.id}: недопустимый id`);
    if (ids.has(t.id)) fail(`дублирующийся id трека: ${t.id}`);
    ids.add(t.id);
    if (files.has(t.file)) fail(`дублирующийся файл трека: ${t.file}`);
    files.add(t.file);
    if (!SAFE_FILE_RE.test(String(t.file))) {
      fail(`${t.id}: недопустимое имя файла ${t.file}`);
      continue;
    }
    if (!Number.isFinite(Number(t.duration)) || Number(t.duration) < 8 || Number(t.duration) > 600) {
      fail(`${t.id}: длительность в манифесте вне 8..600`);
    }
    if (t.source !== 'Jamendo') fail(`${t.id}: источник должен быть Jamendo, а не «${t.source}»`);
    if (String(t.license || '').startsWith('AI-generated') || String(t.subtitle || '').includes('AI-')) {
      fail(`${t.id}: остались следы AI-музыки`);
    }
    if (!t.artist) fail(`${t.id}: не указан исполнитель`);
    if (!isAllowedLicenseUrl(t.licenseUrl)) {
      fail(`${t.id}: лицензия должна быть CC0 или CC BY (${t.licenseUrl || 'нет URL'})`);
    } else if (/publicdomain\/zero/.test(t.licenseUrl)) {
      cc0++;
    } else {
      ccBy++;
    }
    if (!/^https:\/\/(www\.)?jamendo\.com\//.test(String(t.sourceUrl || ''))) {
      fail(`${t.id}: нет ссылки на источник Jamendo`);
    }
    const artist = String(t.artist || '').trim().toLowerCase();
    if (artist) artists.set(artist, (artists.get(artist) || 0) + 1);
    totalSec += Number(t.duration) || 0;
  }
  for (const [artist, count] of artists) {
    if (count > 4) fail(`слишком много треков одного исполнителя «${artist}»: ${count}`);
  }
  if (!failed) {
    ok(
      `треков ${manifest.tracks.length}, исполнителей ${artists.size}, CC BY ${ccBy}, CC0 ${cc0}, ` +
        `суммарно ${(totalSec / 60).toFixed(1)} мин; аудио хранится в KV Worker`,
    );
  }
}

if (failed) {
  console.error(`Проверка ассетов провалена: ${failed} ошиб(ок).`);
  process.exit(1);
}
console.log('Ассеты в порядке.');
