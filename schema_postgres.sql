-- schema_postgres.sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1) Weeks
CREATE TABLE IF NOT EXISTS weeks (
  week_id     BIGSERIAL PRIMARY KEY,
  week_start  DATE NOT NULL UNIQUE,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2) Games
CREATE TABLE IF NOT EXISTS games (
  game_id            BIGSERIAL PRIMARY KEY,
  provider           TEXT NOT NULL DEFAULT 'rawg',
  provider_game_id   BIGINT,
  canonical_title    TEXT NOT NULL,
  multiplayer_only   BOOLEAN NOT NULL DEFAULT TRUE,
  metadata_json      JSONB,
  metadata_fetched_at TIMESTAMPTZ,
  created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (provider, provider_game_id)
);

CREATE INDEX IF NOT EXISTS idx_games_title ON games (canonical_title);

-- 3) Suggestions
CREATE TABLE IF NOT EXISTS suggestions (
  suggestion_id         BIGSERIAL PRIMARY KEY,
  week_id               BIGINT NOT NULL REFERENCES weeks(week_id) ON DELETE CASCADE,
  user_id               BIGINT NOT NULL,           -- Discord user id
  raw_title             TEXT NOT NULL,
  game_id               BIGINT NOT NULL REFERENCES games(game_id) ON DELETE RESTRICT,
  reason_text           TEXT,
  suggestion_message_id BIGINT,                    -- Discord message id for voting
  status                TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','rejected','promoted')),
  created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_suggestions_week ON suggestions (week_id);
CREATE INDEX IF NOT EXISTS idx_suggestions_game ON suggestions (game_id);

-- 4) Votes (idempotent)
CREATE TABLE IF NOT EXISTS votes (
  vote_id        BIGSERIAL PRIMARY KEY,
  week_id        BIGINT NOT NULL REFERENCES weeks(week_id) ON DELETE CASCADE,
  suggestion_id  BIGINT NOT NULL REFERENCES suggestions(suggestion_id) ON DELETE CASCADE,
  user_id        BIGINT NOT NULL,
  vote           SMALLINT NOT NULL CHECK (vote IN (1, -1)),
  created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (week_id, suggestion_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_votes_week ON votes (week_id);
CREATE INDEX IF NOT EXISTS idx_votes_suggestion ON votes (suggestion_id);

-- 5) Sessions (to store games played last week)
CREATE TABLE IF NOT EXISTS sessions (
  session_id       BIGSERIAL PRIMARY KEY,
  week_id          BIGINT NOT NULL REFERENCES weeks(week_id) ON DELETE CASCADE,
  game_id          BIGINT NOT NULL REFERENCES games(game_id) ON DELETE RESTRICT,
  source           TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','voice_inferred')),
  voice_channel_id BIGINT,
  started_at       TIMESTAMPTZ NOT NULL,
  ended_at         TIMESTAMPTZ NOT NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (ended_at > started_at)
);

CREATE INDEX IF NOT EXISTS idx_sessions_week ON sessions (week_id);
CREATE INDEX IF NOT EXISTS idx_sessions_game ON sessions (game_id);

-- 6) Weekly intelligence (single LLM batch output per week)
CREATE TABLE IF NOT EXISTS weekly_intelligence (
  week_id                 BIGINT PRIMARY KEY REFERENCES weeks(week_id) ON DELETE CASCADE,
  model_name              TEXT NOT NULL,
  prompt_version          TEXT NOT NULL,
  constraints_per_suggestion_json JSONB NOT NULL,
  preference_profile_json JSONB NOT NULL,
  variety_constraints_json JSONB NOT NULL,
  poll_json               JSONB,
  discovery_queries_json  JSONB,
  input_hash              TEXT NOT NULL,
  created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7) LLM cache (token saver)
CREATE TABLE IF NOT EXISTS llm_cache (
  cache_key      TEXT PRIMARY KEY,  -- sha256(model+prompt_version+input_hash)
  model_name     TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  input_hash     TEXT NOT NULL,
  response_json  JSONB NOT NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 8) Feedback notes (optional)
CREATE TABLE IF NOT EXISTS feedback (
  feedback_id BIGSERIAL PRIMARY KEY,
  week_id     BIGINT NOT NULL REFERENCES weeks(week_id) ON DELETE CASCADE,
  user_id     BIGINT NOT NULL,
  text        TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 9) Weekly recommendations (top candidates)
CREATE TABLE IF NOT EXISTS weekly_recommendations (
  week_id                   BIGINT NOT NULL REFERENCES weeks(week_id) ON DELETE CASCADE,
  game_id                   BIGINT NOT NULL REFERENCES games(game_id) ON DELETE RESTRICT,
  rank                      SMALLINT NOT NULL CHECK (rank BETWEEN 1 AND 5),
  recommendation_message_id BIGINT,
  created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (week_id, game_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_weekly_recommendations_rank
  ON weekly_recommendations (week_id, rank);

-- 10) Weekly winner (voted top pick)
CREATE TABLE IF NOT EXISTS weekly_winner (
  week_id                   BIGINT PRIMARY KEY REFERENCES weeks(week_id) ON DELETE CASCADE,
  game_id                   BIGINT NOT NULL REFERENCES games(game_id) ON DELETE RESTRICT,
  recommendation_message_id BIGINT,
  decided_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
