-- Точка Звучит — D1 schema

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
  id TEXT PRIMARY KEY,
  starts_at REAL NOT NULL,
  ends_at REAL NOT NULL,
  kind TEXT NOT NULL DEFAULT 'regular',
  payload TEXT NOT NULL,
  built_at INTEGER NOT NULL,
  built_by TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_segments_window ON segments (kind, starts_at, ends_at);
CREATE INDEX IF NOT EXISTS idx_segments_ends ON segments (ends_at);

CREATE TABLE IF NOT EXISTS capsules (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  text TEXT NOT NULL,
  rubric TEXT,
  voice TEXT,
  duration REAL NOT NULL,
  audio_key TEXT NOT NULL,
  link TEXT,
  sources TEXT NOT NULL DEFAULT '[]',
  created_at INTEGER NOT NULL,
  published_at INTEGER,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_capsules_kind ON capsules (kind, active, created_at DESC);

CREATE TABLE IF NOT EXISTS seen (
  guid TEXT PRIMARY KEY,
  first_seen INTEGER NOT NULL,
  title TEXT,
  link TEXT,
  kind TEXT,
  capsule_id TEXT
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  source TEXT NOT NULL,
  level TEXT NOT NULL,
  message TEXT NOT NULL,
  data TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts DESC);
