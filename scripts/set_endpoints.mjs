#!/usr/bin/env node
// Прописывает адрес Cloudflare Worker в public/embed.js и public/admin/admin.js.
//
// Cloudflare Pages не умеет проксировать /api/* на внешний домен через _redirects
// (proxying поддерживает только относительные URL), поэтому виджет и админка
// обращаются к Worker напрямую: у Worker включён CORS для всех /api/*.
//
// Использование:
//   node scripts/set_endpoints.mjs --worker https://tochka-zvuchit-api.<sub>.workers.dev
//   WORKER_URL=https://... node scripts/set_endpoints.mjs
//
// После запуска закоммитьте изменённые public/embed.js и public/admin/admin.js
// и задеплойте Pages.
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PUBLIC = resolve(ROOT, 'public');

function arg(name) {
  const i = process.argv.indexOf(name);
  return i >= 0 ? process.argv[i + 1] : undefined;
}

function normalizeOrigin(raw, label) {
  if (!raw) throw new Error(`Не задан ${label}. Пример: --worker https://tochka-zvuchit-api.example.workers.dev`);
  let u;
  try {
    u = new URL(raw);
  } catch {
    throw new Error(`${label} не является корректным URL: ${raw}`);
  }
  if (u.protocol !== 'https:') throw new Error(`${label} должен начинаться с https://`);
  if (u.username || u.password || u.search || u.hash) throw new Error(`${label} не должен содержать логин/пароль/query/hash`);
  return u.origin;
}

const workerOrigin = normalizeOrigin(arg('--worker') || process.env.WORKER_URL, 'URL Worker');

const targets = [
  { rel: 'public/embed.js', label: 'embed.js (виджет)' },
  { rel: 'public/admin/admin.js', label: 'admin/admin.js (пульт редакции)' },
];

for (const target of targets) {
  const file = resolve(ROOT, target.rel);
  let src = readFileSync(file, 'utf8');
  // Заменяем первую строку вида: var DEFAULT_API_BASE = '...';
  const re = /var DEFAULT_API_BASE = '[^']*';/;
  if (!re.test(src)) throw new Error(`В ${target.rel} не найдена строка DEFAULT_API_BASE`);
  src = src.replace(re, `var DEFAULT_API_BASE = '${workerOrigin}';`);
  writeFileSync(file, src, 'utf8');
  console.log(`patched ${target.rel} (${target.label}): DEFAULT_API_BASE = ${workerOrigin}`);
}

if (process.argv.includes('--direct')) {
  console.log('Флаг --direct больше не нужен: прямое подключение к Worker теперь вариант по умолчанию.');
}
console.log('Готово. Дальше: закоммитьте public/embed.js и public/admin/admin.js и задеплойте Pages:');
console.log('  npx wrangler pages deploy public --project-name tochka-zvuchit --branch main');
