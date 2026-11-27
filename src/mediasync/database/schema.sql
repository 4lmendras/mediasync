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
CREATE TABLE IF NOT EXISTS arr_media_sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  webhook_event_id INTEGER NOT NULL REFERENCES arr_webhook_events(id) ON DELETE CASCADE,
  source_app TEXT NOT NULL, source_role TEXT NOT NULL, event_type TEXT NOT NULL,
  is_upgrade INTEGER NOT NULL DEFAULT 0, media_key TEXT NOT NULL, media_type TEXT NOT NULL,
  title TEXT, year INTEGER, season_number INTEGER, episode_number INTEGER, episode_tvdb_id TEXT,
  arr_path TEXT, media_path TEXT, path_mapping_status TEXT NOT NULL, quality TEXT,
  width INTEGER, height INTEGER, audio_languages_json TEXT NOT NULL DEFAULT '[]',
  subtitle_languages_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL,
  UNIQUE(webhook_event_id, media_key)
);
CREATE INDEX IF NOT EXISTS arr_media_sources_identity
  ON arr_media_sources(media_key, source_role, created_at DESC);

CREATE TABLE IF NOT EXISTS pair_validations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  media_key TEXT NOT NULL,
  state TEXT NOT NULL,
  source_snapshot_json TEXT NOT NULL,
  result_json TEXT NOT NULL DEFAULT '{}',
  error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pair_validations_state_created
  ON pair_validations(state, created_at);
CREATE INDEX IF NOT EXISTS pair_validations_media_created
  ON pair_validations(media_key, created_at DESC);
CREATE TABLE IF NOT EXISTS pair_validation_decisions (
  id TEXT PRIMARY KEY,
  validation_id INTEGER NOT NULL REFERENCES pair_validations(id),
  decision TEXT NOT NULL,
  actor TEXT NOT NULL DEFAULT 'web',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pair_validation_decisions_validation
  ON pair_validation_decisions(validation_id, created_at DESC);
CREATE TABLE IF NOT EXISTS pair_validation_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  validation_id INTEGER NOT NULL REFERENCES pair_validations(id),
  created_at TEXT NOT NULL,
  stage TEXT NOT NULL,
  message TEXT NOT NULL,
  details_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS pair_validation_events_validation
  ON pair_validation_events(validation_id, created_at);

CREATE TABLE IF NOT EXISTS arr_service_settings (
  instance_key TEXT PRIMARY KEY,
  base_url TEXT NOT NULL DEFAULT '',
  api_key_ciphertext TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS arr_catalog_items (
  instance_key TEXT NOT NULL,
  media_key TEXT NOT NULL,
  media_type TEXT NOT NULL,
  parent_key TEXT,
  season_number INTEGER,
  episode_number INTEGER,
  payload_json TEXT NOT NULL,
  synced_at TEXT NOT NULL,
  PRIMARY KEY(instance_key, media_key)
);
CREATE INDEX IF NOT EXISTS arr_catalog_parent ON arr_catalog_items(parent_key, season_number, episode_number);
CREATE TABLE IF NOT EXISTS arr_instance_sync (
  instance_key TEXT PRIMARY KEY,
  state TEXT NOT NULL,
  message TEXT NOT NULL DEFAULT '',
  item_count INTEGER NOT NULL DEFAULT 0,
  synced_at TEXT
);
CREATE TABLE IF NOT EXISTS app_settings (
  setting_key TEXT PRIMARY KEY,
  setting_value TEXT NOT NULL
);
