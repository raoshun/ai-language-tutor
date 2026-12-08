-- 04 §1 の物理スキーマ。UTF-8 / PRAGMA foreign_keys = ON / journal_mode = WAL は db.py で設定する。
CREATE TABLE scenes (
  id                TEXT PRIMARY KEY,            -- "sc_<ulid>"
  title             TEXT NOT NULL,
  topic             TEXT,
  level             TEXT NOT NULL,               -- A1 | A2 | B1 | B2
  language          TEXT NOT NULL DEFAULT 'en',  -- 会話の言語（当面は en のみ）
  summary           TEXT,                        -- 日本語
  payload_json      TEXT NOT NULL,               -- DialogueScene（04 §3）
  source            TEXT NOT NULL CHECK (source IN ('generated','seed')),
  status            TEXT NOT NULL CHECK (status IN ('unused','consumed','archived')),
  validation_json,                               -- 検証結果。警告を UI に出すために保持
  prompt_tokens     INTEGER,
  completion_tokens INTEGER,
  reasoning_tokens  INTEGER,
  generation_secs   REAL,
  created_at        TEXT NOT NULL,
  consumed_at       TEXT
);
CREATE INDEX idx_scenes_status ON scenes(status, created_at);

CREATE TABLE scene_word_pools (
  scene_id       TEXT NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
  turn_index     INTEGER NOT NULL,
  pool_json      TEXT NOT NULL,   -- 決定論生成済みの word pool（06 §4）。再生産可能だが再現のために保存
  created_at     TEXT NOT NULL,
  PRIMARY KEY (scene_id, turn_index)
);

CREATE TABLE scene_jobs (
  id           TEXT PRIMARY KEY,                 -- "sj_<ulid>"
  state        TEXT NOT NULL CHECK (state IN ('queued','running','succeeded','failed')),
  request_json TEXT NOT NULL,                    -- {speaker_count, level, seed, purpose}
  scene_id     TEXT REFERENCES scenes(id),
  error_code   TEXT,
  error_msg    TEXT,
  attempts     INTEGER NOT NULL DEFAULT 0,
  created_at   TEXT NOT NULL,
  started_at   TEXT,
  finished_at  TEXT
);
CREATE INDEX idx_scene_jobs_state ON scene_jobs(state, created_at);

CREATE TABLE sessions (
  id               TEXT PRIMARY KEY,             -- "se_<ulid>"
  app              TEXT NOT NULL CHECK (app IN ('speaking','listening')),
  scene_id         TEXT NOT NULL REFERENCES scenes(id),
  user_speaker_id  TEXT NOT NULL,
  status           TEXT NOT NULL CHECK (status IN ('running','finished','abandoned')),
  current_index    INTEGER NOT NULL DEFAULT 0,
  score_total      REAL NOT NULL DEFAULT 0,
  started_at       TEXT NOT NULL,
  finished_at      TEXT
);
CREATE INDEX idx_sessions_scene ON sessions(scene_id);

CREATE TABLE attempts (
  id           TEXT PRIMARY KEY,                 -- "at_<ulid>"
  session_id   TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  turn_index   INTEGER NOT NULL,
  kind         TEXT NOT NULL CHECK (kind IN ('read_aloud','assemble','skip')),
  payload_json TEXT NOT NULL,                    -- 04 §3.3 の AttemptPayload（試行ログは保存必須）
  result_json  TEXT NOT NULL,                    -- 採点結果（ScoringResult）
  score        REAL NOT NULL DEFAULT 0,
  duration_ms  INTEGER,
  created_at   TEXT NOT NULL
);
CREATE INDEX idx_attempts_session ON attempts(session_id, turn_index);

CREATE TABLE feedback_messages (
  id          TEXT PRIMARY KEY,
  session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  content     TEXT NOT NULL,
  created_at  TEXT NOT NULL
);
