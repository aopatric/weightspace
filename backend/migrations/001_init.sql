-- initial weightspace schema: users, hashed sessions, server-owned active runs,
-- immutable run history, and a transactional best_runs leaderboard table.

CREATE TABLE users (
    user_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    github_id BIGINT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW() NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT NOW() NOT NULL,
    CONSTRAINT users_display_name_length CHECK (
        CHAR_LENGTH(display_name) BETWEEN 1 AND 64
    )
);

CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW() NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT sessions_token_hash_length CHECK (CHAR_LENGTH(token_hash) = 64),
    CONSTRAINT sessions_expires_after_created CHECK (expires_at > created_at)
);

CREATE INDEX idx_sessions_user_id ON sessions (user_id);
CREATE INDEX idx_sessions_expires_at ON sessions (expires_at);

CREATE TABLE active_runs (
    user_id BIGINT PRIMARY KEY REFERENCES users (user_id) ON DELETE CASCADE,
    run_id UUID DEFAULT GEN_RANDOM_UUID() NOT NULL UNIQUE,
    level_id TEXT NOT NULL,
    started_at TIMESTAMPTZ DEFAULT NOW() NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT active_runs_level_id_nonempty CHECK (CHAR_LENGTH(level_id) > 0),
    CONSTRAINT active_runs_expires_after_started CHECK (expires_at > started_at)
);

CREATE TABLE runs (
    run_id UUID PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    level_id TEXT NOT NULL,
    score INTEGER NOT NULL,
    rows_correct INTEGER NOT NULL,
    total_rows INTEGER NOT NULL,
    worst_margin_units INTEGER NOT NULL,
    margin_bonus INTEGER NOT NULL,
    seconds_left INTEGER NOT NULL,
    weights_json JSONB NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    submitted_at TIMESTAMPTZ DEFAULT NOW() NOT NULL,
    CONSTRAINT runs_level_id_nonempty CHECK (CHAR_LENGTH(level_id) > 0),
    CONSTRAINT runs_score_nonnegative CHECK (score >= 0),
    CONSTRAINT runs_rows_correct_nonnegative CHECK (rows_correct >= 0),
    CONSTRAINT runs_total_rows_positive CHECK (total_rows > 0),
    CONSTRAINT runs_rows_correct_le_total CHECK (rows_correct <= total_rows),
    CONSTRAINT runs_margin_bonus_nonnegative CHECK (margin_bonus >= 0),
    CONSTRAINT runs_seconds_left_nonnegative CHECK (seconds_left >= 0),
    CONSTRAINT runs_submitted_ge_started CHECK (submitted_at >= started_at)
);

CREATE INDEX idx_runs_user_level_submitted
ON runs (user_id, level_id, submitted_at DESC);

CREATE TABLE best_runs (
    level_id TEXT NOT NULL,
    user_id BIGINT NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    run_id UUID NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    score INTEGER NOT NULL,
    rows_correct INTEGER NOT NULL,
    total_rows INTEGER NOT NULL,
    worst_margin_units INTEGER NOT NULL,
    margin_bonus INTEGER NOT NULL,
    seconds_left INTEGER NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (level_id, user_id),
    CONSTRAINT best_runs_level_id_nonempty CHECK (CHAR_LENGTH(level_id) > 0),
    CONSTRAINT best_runs_score_nonnegative CHECK (score >= 0),
    CONSTRAINT best_runs_rows_correct_nonnegative CHECK (rows_correct >= 0),
    CONSTRAINT best_runs_total_rows_positive CHECK (total_rows > 0),
    CONSTRAINT best_runs_rows_correct_le_total CHECK (
        rows_correct <= total_rows
    ),
    CONSTRAINT best_runs_margin_bonus_nonnegative CHECK (margin_bonus >= 0),
    CONSTRAINT best_runs_seconds_left_nonnegative CHECK (seconds_left >= 0)
);

CREATE INDEX idx_best_runs_leaderboard
ON best_runs (level_id, score DESC, submitted_at ASC, user_id ASC);
