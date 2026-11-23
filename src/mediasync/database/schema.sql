PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS batches (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL, label TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, batch_id TEXT REFERENCES batches(id), state TEXT NOT NULL,
  reference_path TEXT NOT NULL, secondary_path TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  progress INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT 'queued',
  result_json TEXT NOT NULL DEFAULT '{}', error TEXT
);
CREATE INDEX IF NOT EXISTS jobs_state_created ON jobs(state, created_at);
CREATE INDEX IF NOT EXISTS jobs_batch ON jobs(batch_id);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id),
  created_at TEXT NOT NULL, stage TEXT NOT NULL, message TEXT NOT NULL,
  progress INTEGER, details_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS decisions (
  id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id), kind TEXT NOT NULL,
  actor TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS arr_webhook_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_app TEXT NOT NULL CHECK(source_app IN ('radarr', 'sonarr')),
  source_role TEXT NOT NULL CHECK(source_role IN ('library', 'upgrade')),
  payload_hash TEXT NOT NULL,
  event_type TEXT NOT NULL DEFAULT 'unknown',
  received_at TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  UNIQUE(source_app, source_role, payload_hash)
);
CREATE INDEX IF NOT EXISTS arr_webhook_events_received
  ON arr_webhook_events(received_at DESC);
