#!/usr/bin/env node
// Проверяет статические аудио-ассеты, манифест и контракт длительностей с Worker.
import { existsSync, readFileSync, statSync } from 'node:fs';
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
  let totalSec = 0;
  for (const t of manifest.tracks) {
    if (!t || !t.id || !t.file) {
      fail('трек без id/file');
      continue;
    }
    if (ids.has(t.id)) fail(`дублирующийся id трека: ${t.id}`);
    ids.add(t.id);
    if (files.has(t.file)) fail(`дублирующийся файл трека: ${t.file}`);
    files.add(t.file);
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.m4a$/i.test(t.file)) {
      fail(`${t.id}: недопустимое имя файла ${t.file}`);
      continue;
    }
    if (!Number.isFinite(Number(t.duration)) || Number(t.duration) < 8 || Number(t.duration) > 600) {
      fail(`${t.id}: длительность в манифесте вне 8..600`);
    }
    totalSec += Number(t.duration) || 0;
    const file = resolve(PUBLIC, 'media/music', t.file);
    if (!existsSync(file)) {
      fail(`${t.id}: файл media/music/${t.file} отсутствует`);
      continue;
    }
    const size = statSync(file).size;
    if (size < 12000) {
      fail(`${t.id}: подозрительно маленький файл (${size} байт)`);
      continue;
    }
    if (!isM4a(file)) {
      fail(`${t.id}: нет ftyp-заголовка M4A`);
      continue;
    }
    try {
      const dur = probeDuration(file);
      if (Math.abs(dur - Number(t.duration)) > 0.35) {
        fail(`${t.id}: длительность файла ${dur.toFixed(2)} с != манифест ${t.duration}`);
      }
    } catch (e) {
      fail(`${t.id}: ffprobe не смог прочитать файл`);
    }
  }
  if (!failed) ok(`все файлы на месте; суммарно ${(totalSec / 60).toFixed(1)} мин музыки`);
}

if (failed) {
  console.error(`Проверка ассетов провалена: ${failed} ошиб(ок).`);
  process.exit(1);
}
console.log('Ассеты в порядке.');
