// Minimal D1 / KV shims backed by node:sqlite and Map, used by Worker integration
// tests on machines where workerd (wrangler local dev) cannot start.
// Production code is untouched: these objects implement only the subset of the
// Cloudflare bindings the Worker uses.

import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const MIGRATION = resolve(HERE, '../migrations/0001_init.sql');

function norm(v) {
  if (v === undefined) return null;
  if (typeof v === 'boolean') return v ? 1 : 0;
  return v;
}

class FakeStatement {
  constructor(db, sql) {
    this.db = db;
    this.sql = sql;
    this.params = [];
  }

  bind(...args) {
    this.params = args.map(norm);
    return this;
  }

  all() {
    const stmt = this.db.prepare(this.sql);
    const rows = stmt.all(...this.params).map((row) => ({ ...row }));
    return { success: true, results: rows, meta: { changes: 0 } };
  }

  first(col) {
    const rows = this.all().results;
    if (!rows.length) return null;
    return col ? rows[0][col] : rows[0];
  }

  run() {
    const stmt = this.db.prepare(this.sql);
    const info = stmt.run(...this.params);
    return {
      success: true,
      results: [],
      meta: { changes: Number(info.changes), last_row_id: Number(info.lastInsertRowid) },
    };
  }
}

export class FakeD1 {
  constructor() {
    this.db = new DatabaseSync(':memory:');
  }

  exec(sql) {
    this.db.exec(sql);
  }

  prepare(sql) {
    return new FakeStatement(this.db, sql);
  }

  async batch(stmts) {
    this.db.exec('BEGIN');
    try {
      const out = [];
      for (const s of stmts) out.push(s.run());
      this.db.exec('COMMIT');
      return out;
    } catch (err) {
      try {
        this.db.exec('ROLLBACK');
      } catch {
        // ignore
      }
      throw err;
    }
  }
}

export class FakeKV {
  constructor() {
    this.map = new Map();
  }

  async get(key, type) {
    const entry = this.map.get(key);
    if (!entry) return null;
    if (type === 'arrayBuffer') {
      return entry.value.buffer.slice(entry.value.byteOffset, entry.value.byteOffset + entry.value.byteLength);
    }
    if (type === 'json') return JSON.parse(new TextDecoder().decode(entry.value));
    return new TextDecoder().decode(entry.value);
  }

  async put(key, value, opts = {}) {
    let bytes;
    if (typeof value === 'string') bytes = new TextEncoder().encode(value);
    else if (value instanceof Uint8Array) bytes = new Uint8Array(value);
    else if (value instanceof ArrayBuffer) bytes = new Uint8Array(value.slice(0));
    else throw new Error('FakeKV: unsupported value type');
    this.map.set(key, { value: bytes, metadata: opts.metadata || {} });
  }

  async delete(key) {
    this.map.delete(key);
  }

  async list(opts = {}) {
    const prefix = opts.prefix || '';
    const keys = [...this.map.keys()]
      .filter((k) => k.startsWith(prefix))
      .sort()
      .map((name) => ({ name, metadata: this.map.get(name).metadata }));
    return { keys, list_complete: true, cacheStatus: null };
  }
}

export function createEnv(overrides = {}) {
  const DB = new FakeD1();
  DB.exec(readFileSync(MIGRATION, 'utf8'));
  return {
    DB,
    CAPSULES: new FakeKV(),
    ADMIN_TOKEN: 'test-admin-token-9f3a',
    PIPELINE_TOKEN: 'test-pipeline-token-7c1b',
    GITHUB_REPO: 'jam2807/tochka-zvuchit',
    GITHUB_REF: 'main',
    ASSETS_BASE: 'https://tochka-zvuchit.jam85.workers.dev',
    ...overrides,
  };
}

/** Replace global fetch for the duration of fn; returns recorded calls. */
export async function withFetch(handler, fn) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (input, init = {}) => {
    const url = typeof input === 'string' ? input : input.url;
    const method = (init.method || 'GET').toUpperCase();
    const headers = init.headers || {};
    const call = { url, method, headers, body: init.body || null };
    calls.push(call);
    return handler(url, init, call);
  };
  try {
    return await fn(calls);
  } finally {
    globalThis.fetch = original;
  }
}

export function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/** A realistic fake D1 capsule row builder for schedule tests. */
export function insertCapsule(db, c) {
  db.prepare(
    `INSERT INTO capsules (id, kind, title, text, rubric, voice, duration, audio_key, link, sources, created_at, published_at, active)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
  )
    .bind(
      c.id,
      c.kind,
      c.title || `Капсула ${c.id}`,
      c.text || 'Текст новостной капсулы для проверки.',
      c.rubric || null,
      c.voice || 'dmitri',
      c.duration,
      `capsule:${c.id}`,
      c.link || null,
      JSON.stringify(c.sources || []),
      c.createdAt,
      c.publishedAt || c.createdAt,
      c.active == null ? 1 : c.active,
    )
    .run();
}

export function sampleM4a(bytes = 9000, fill = 7) {
  const buf = new Uint8Array(bytes).fill(fill);
  buf[4] = 0x66; // f
  buf[5] = 0x74; // t
  buf[6] = 0x79; // y
  buf[7] = 0x70; // p
  buf[8] = 0x4d; // M
  buf[9] = 0x34; // 4
  buf[10] = 0x41; // A
  buf[11] = 0x20; // space
  return buf;
}
