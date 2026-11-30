"""raw parameterized postgresql queries for weightspace."""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import uuid
from collections.abc import Mapping
from typing import Any

import psycopg
from psycopg.types import json as pg_json

from weightspace import engine


class ActiveRunNotFoundError(LookupError):
    """submitted run_id does not match an active run for the user."""


@dataclasses.dataclass(frozen=True)
class User:
    """registered player account backed by github oauth."""

    user_id: int
    github_id: int
    display_name: str
    created_at: datetime.datetime
    updated_at: datetime.datetime


@dataclasses.dataclass(frozen=True)
class ActiveRun:
    """in-progress timed puzzle attempt owned by the server clock."""

    run_id: uuid.UUID
    user_id: int
    level_id: str
    started_at: datetime.datetime
    expires_at: datetime.datetime


@dataclasses.dataclass(frozen=True)
class Run:
    """completed, scored puzzle submission stored in run history."""

    run_id: uuid.UUID
    user_id: int
    level_id: str
    score: int
    rows_correct: int
    total_rows: int
    worst_margin_units: int
    margin_bonus: int
    seconds_left: int
    weights_json: dict[str, Any]
    started_at: datetime.datetime
    submitted_at: datetime.datetime


@dataclasses.dataclass(frozen=True)
class LeaderboardEntry:
    """single ranked player row on a level leaderboard."""

    rank: int
    user_id: int
    display_name: str
    run_id: uuid.UUID
    score: int
    rows_correct: int
    total_rows: int
    worst_margin_units: int
    margin_bonus: int
    seconds_left: int
    submitted_at: datetime.datetime


@dataclasses.dataclass(frozen=True)
class LeaderboardPage:
    """paginated leaderboard slice along with total ranked player count."""

    entries: tuple[LeaderboardEntry, ...]
    total_players: int


def hash_session_token(raw_token: str) -> str:
    """returns the 64-character lowercase SHA-256 hex digest of a session token.

    Args:
        raw_token: opaque secret token issued to the browser cookie.

    Returns:
        64-character lowercase hex digest safe to store in sessions.token_hash.

    Raises:
        ValueError: if raw_token is empty.
    """
    if not raw_token:
        raise ValueError("raw_token must be a non-empty string.")
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _utc_now(now: datetime.datetime | None) -> datetime.datetime:
    return now if now is not None else datetime.datetime.now(datetime.UTC)


def _require_row(
    row: tuple[Any, ...] | None, operation: str
) -> tuple[Any, ...]:
    if row is None:
        raise RuntimeError(
            f"Expected RETURNING row from {operation}, got None."
        )
    return row


def _row_to_user(row: tuple[Any, ...]) -> User:
    return User(
        user_id=row[0],
        github_id=row[1],
        display_name=row[2],
        created_at=row[3],
        updated_at=row[4],
    )


def _row_to_active_run(row: tuple[Any, ...]) -> ActiveRun:
    return ActiveRun(
        run_id=row[0],
        user_id=row[1],
        level_id=row[2],
        started_at=row[3],
        expires_at=row[4],
    )


def _row_to_run(row: tuple[Any, ...]) -> Run:
    return Run(
        run_id=row[0],
        user_id=row[1],
        level_id=row[2],
        score=row[3],
        rows_correct=row[4],
        total_rows=row[5],
        worst_margin_units=row[6],
        margin_bonus=row[7],
        seconds_left=row[8],
        weights_json=row[9],
        started_at=row[10],
        submitted_at=row[11],
    )


def upsert_github_user(
    conn: psycopg.Connection[Any],
    github_id: int,
    display_name: str,
) -> User:
    """creates a user for github_id or updates their display_name on login.

    Args:
        conn: open psycopg connection.
        github_id: stable numeric github user identifier.
        display_name: public display name (1 to 64 characters).

    Returns:
        the created or updated User record.
    """
    sql = """
        INSERT INTO users (github_id, display_name)
        VALUES (%s, %s)
        ON CONFLICT (github_id) DO UPDATE
           SET display_name = EXCLUDED.display_name,
               updated_at = NOW()
        RETURNING user_id, github_id, display_name, created_at, updated_at;
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql, (github_id, display_name))
        row = _require_row(cur.fetchone(), "upsert_github_user")
    return _row_to_user(row)


def get_user(conn: psycopg.Connection[Any], user_id: int) -> User | None:
    """fetches a user by internal user_id, or None if not found.

    Args:
        conn: open psycopg connection.
        user_id: internal surrogate user key.

    Returns:
        matching User or None.
    """
    sql = """
        SELECT user_id, github_id, display_name, created_at, updated_at
          FROM users
         WHERE user_id = %s;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        row = cur.fetchone()
    return _row_to_user(row) if row is not None else None


def delete_user(conn: psycopg.Connection[Any], user_id: int) -> bool:
    """deletes a user and cascades to sessions, active runs, and run history.

    Args:
        conn: open psycopg connection.
        user_id: internal surrogate user key.

    Returns:
        True if a user row was deleted, False if user_id did not exist.
    """
    sql = "DELETE FROM users WHERE user_id = %s;"
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        return cur.rowcount > 0


def create_session(
    conn: psycopg.Connection[Any],
    user_id: int,
    token_hash: str,
    expires_at: datetime.datetime,
    *,
    created_at: datetime.datetime | None = None,
) -> None:
    """inserts a hashed browser session token for user_id.

    Args:
        conn: open psycopg connection.
        user_id: owning user's internal key.
        token_hash: 64-char SHA-256 hex digest from hash_session_token().
        expires_at: UTC timestamp after which the session is invalid.
        created_at: optional explicit UTC creation timestamp (mainly for tests).
    """
    sql = """
        INSERT INTO sessions (token_hash, user_id, created_at, expires_at)
        VALUES (%s, %s, %s, %s);
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            sql, (token_hash, user_id, _utc_now(created_at), expires_at)
        )


def get_user_by_session(
    conn: psycopg.Connection[Any],
    token_hash: str,
    *,
    now: datetime.datetime | None = None,
) -> User | None:
    """resolves a non-expired session token hash to its owning User.

    Args:
        conn: open psycopg connection.
        token_hash: 64-char SHA-256 hex digest of the cookie token.
        now: reference UTC timestamp for expiry checks; defaults to current UTC.

    Returns:
        owning User if the session exists and is unexpired, else None.
    """
    sql = """
        SELECT u.user_id, u.github_id, u.display_name,
               u.created_at, u.updated_at
          FROM sessions AS s
          JOIN users AS u
            ON u.user_id = s.user_id
         WHERE s.token_hash = %s
           AND s.expires_at > %s;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (token_hash, _utc_now(now)))
        row = cur.fetchone()
    return _row_to_user(row) if row is not None else None


def delete_session(conn: psycopg.Connection[Any], token_hash: str) -> bool:
    """revokes a single session by its token hash.

    Args:
        conn: open psycopg connection.
        token_hash: 64-char SHA-256 hex digest of the session to revoke.

    Returns:
        True if a session row was deleted, False otherwise.
    """
    sql = "DELETE FROM sessions WHERE token_hash = %s;"
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql, (token_hash,))
        return cur.rowcount > 0


def purge_expired_sessions(
    conn: psycopg.Connection[Any],
    *,
    now: datetime.datetime | None = None,
) -> int:
    """deletes all sessions expired at or before now.

    Args:
        conn: open psycopg connection.
        now: reference UTC timestamp; defaults to current UTC.

    Returns:
        number of expired session rows removed.
    """
    sql = "DELETE FROM sessions WHERE expires_at <= %s;"
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql, (_utc_now(now),))
        return cur.rowcount


def start_run(
    conn: psycopg.Connection[Any],
    user_id: int,
    level_id: str,
    time_limit_seconds: int,
    *,
    started_at: datetime.datetime | None = None,
) -> ActiveRun:
    """starts a timed run for user_id, replacing any existing active run.

    Args:
        conn: open psycopg connection.
        user_id: player starting the run.
        level_id: level slug being attempted.
        time_limit_seconds: positive time limit in seconds for the level.
        started_at: optional explicit UTC start timestamp (mainly for tests).

    Returns:
        the newly created ActiveRun with a fresh run_id.

    Raises:
        ValueError: if time_limit_seconds is not positive.
    """
    if time_limit_seconds <= 0:
        raise ValueError(
            f"time_limit_seconds must be positive, got {time_limit_seconds}."
        )
    start_ts = _utc_now(started_at)
    expires_ts = start_ts + datetime.timedelta(seconds=time_limit_seconds)
    sql = """
        INSERT INTO active_runs (user_id, level_id, started_at, expires_at)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE
           SET run_id = GEN_RANDOM_UUID(),
               level_id = EXCLUDED.level_id,
               started_at = EXCLUDED.started_at,
               expires_at = EXCLUDED.expires_at
        RETURNING run_id, user_id, level_id, started_at, expires_at;
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql, (user_id, level_id, start_ts, expires_ts))
        row = _require_row(cur.fetchone(), "start_run")
    return _row_to_active_run(row)


def get_active_run(
    conn: psycopg.Connection[Any], user_id: int
) -> ActiveRun | None:
    """returns the user's current active run, or None if none is in progress.

    Args:
        conn: open psycopg connection.
        user_id: player to inspect.

    Returns:
        ActiveRun if one exists for user_id, else None.
    """
    sql = """
        SELECT run_id, user_id, level_id, started_at, expires_at
          FROM active_runs
         WHERE user_id = %s;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        row = cur.fetchone()
    return _row_to_active_run(row) if row is not None else None


def abandon_run(conn: psycopg.Connection[Any], user_id: int) -> bool:
    """deletes any in-progress active run for user_id without recording a score.

    Args:
        conn: open psycopg connection.
        user_id: player abandoning their active run.

    Returns:
        True if an active run existed and was removed, False otherwise.
    """
    sql = "DELETE FROM active_runs WHERE user_id = %s;"
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        return cur.rowcount > 0


def complete_run(
    conn: psycopg.Connection[Any],
    *,
    run_id: uuid.UUID,
    user_id: int,
    eval_result: engine.EvalResult,
    weights_payload: Mapping[str, Any],
    submitted_at: datetime.datetime | None = None,
) -> Run:
    """atomically finishes an active run, saves it, and updates best_runs.

    pops the matching active_runs row, inserts the immutable runs row, and
    conditionally upserts best_runs (only replacing an existing best when the
    new score is strictly higher, preserving earlier submitted_at on ties)
    inside a single database transaction.

    Args:
        conn: open psycopg connection.
        run_id: UUID of the active run being submitted.
        user_id: player submitting the run.
        eval_result: official score breakdown produced by engine.evaluate().
        weights_payload: JSON-serializable submitted weights and biases dict.
        submitted_at: optional explicit UTC submission timestamp.

    Returns:
        the persisted Run record.

    Raises:
        ActiveRunNotFoundError: if no matching (run_id, user_id) row exists in
            active_runs (already submitted, abandoned, or wrong user).
    """
    submit_ts = _utc_now(submitted_at)
    pop_sql = """
        DELETE FROM active_runs
         WHERE run_id = %s
           AND user_id = %s
        RETURNING level_id, started_at;
    """
    insert_run_sql = """
        INSERT INTO runs (
            run_id, user_id, level_id, score, rows_correct, total_rows,
            worst_margin_units, margin_bonus, seconds_left, weights_json,
            started_at, submitted_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING run_id, user_id, level_id, score, rows_correct, total_rows,
                  worst_margin_units, margin_bonus, seconds_left, weights_json,
                  started_at, submitted_at;
    """
    upsert_best_sql = """
        INSERT INTO best_runs (
            level_id, user_id, run_id, score, rows_correct, total_rows,
            worst_margin_units, margin_bonus, seconds_left, submitted_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (level_id, user_id) DO UPDATE
           SET run_id = EXCLUDED.run_id,
               score = EXCLUDED.score,
               rows_correct = EXCLUDED.rows_correct,
               total_rows = EXCLUDED.total_rows,
               worst_margin_units = EXCLUDED.worst_margin_units,
               margin_bonus = EXCLUDED.margin_bonus,
               seconds_left = EXCLUDED.seconds_left,
               submitted_at = EXCLUDED.submitted_at
         WHERE EXCLUDED.score > best_runs.score;
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(pop_sql, (run_id, user_id))
        active_row = cur.fetchone()
        if active_row is None:
            raise ActiveRunNotFoundError(
                f"No active run {run_id} found for user_id {user_id}."
            )
        level_id, started_at = active_row

        cur.execute(
            insert_run_sql,
            (
                run_id,
                user_id,
                level_id,
                eval_result.score,
                eval_result.rows_correct,
                eval_result.total_rows,
                eval_result.worst_margin_units,
                eval_result.margin_bonus,
                eval_result.seconds_left,
                pg_json.Jsonb(dict(weights_payload)),
                started_at,
                submit_ts,
            ),
        )
        run_row = _require_row(cur.fetchone(), "complete_run")

        cur.execute(
            upsert_best_sql,
            (
                level_id,
                user_id,
                run_id,
                eval_result.score,
                eval_result.rows_correct,
                eval_result.total_rows,
                eval_result.worst_margin_units,
                eval_result.margin_bonus,
                eval_result.seconds_left,
                submit_ts,
            ),
        )

    return _row_to_run(run_row)


def get_leaderboard_page(
    conn: psycopg.Connection[Any],
    level_id: str,
    *,
    limit: int = 20,
    offset: int = 0,
) -> LeaderboardPage:
    """returns a paginated slice of the level leaderboard from best_runs.

    players are ordered by highest score first, breaking ties by earliest
    submitted_at and then lowest user_id.

    Args:
        conn: open psycopg connection.
        level_id: level slug to query.
        limit: maximum entries to return (at least 1).
        offset: number of leading entries to skip (at least 0).

    Returns:
        LeaderboardPage containing ranked entries and total_players count.

    Raises:
        ValueError: if limit < 1 or offset < 0.
    """
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}.")
    if offset < 0:
        raise ValueError(f"offset must be non-negative, got {offset}.")

    count_sql = "SELECT COUNT(*) FROM best_runs WHERE level_id = %s;"
    page_sql = """
        SELECT b.user_id, u.display_name, b.run_id, b.score, b.rows_correct,
               b.total_rows, b.worst_margin_units, b.margin_bonus,
               b.seconds_left, b.submitted_at
          FROM best_runs AS b
          JOIN users AS u
            ON u.user_id = b.user_id
         WHERE b.level_id = %s
         ORDER BY b.score DESC, b.submitted_at ASC, b.user_id ASC
         LIMIT %s
        OFFSET %s;
    """
    with conn.cursor() as cur:
        cur.execute(count_sql, (level_id,))
        count_row = cur.fetchone()
        total_players = int(count_row[0]) if count_row is not None else 0

        cur.execute(page_sql, (level_id, limit, offset))
        rows = cur.fetchall()

    entries = tuple(
        LeaderboardEntry(
            rank=offset + idx + 1,
            user_id=row[0],
            display_name=row[1],
            run_id=row[2],
            score=row[3],
            rows_correct=row[4],
            total_rows=row[5],
            worst_margin_units=row[6],
            margin_bonus=row[7],
            seconds_left=row[8],
            submitted_at=row[9],
        )
        for idx, row in enumerate(rows)
    )
    return LeaderboardPage(entries=entries, total_players=total_players)


def get_user_rank(
    conn: psycopg.Connection[Any],
    level_id: str,
    user_id: int,
) -> int | None:
    """returns the 1-based leaderboard rank for user_id on level_id, or None.

    Args:
        conn: open psycopg connection.
        level_id: level slug to query.
        user_id: player whose rank to look up.

    Returns:
        1-based integer rank if the player has a best_runs entry, else None.
    """
    sql = """
        WITH ranked AS (
            SELECT user_id,
                   ROW_NUMBER() OVER (
                       ORDER BY score DESC, submitted_at ASC, user_id ASC
                   ) AS rank
              FROM best_runs
             WHERE level_id = %s
        )
        SELECT rank
          FROM ranked
         WHERE user_id = %s;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (level_id, user_id))
        row = cur.fetchone()
    return int(row[0]) if row is not None else None


def get_solved_level_ids(
    conn: psycopg.Connection[Any],
    user_id: int,
) -> tuple[str, ...]:
    """returns sorted level_ids where user_id has a fully correct run.

    Args:
        conn: open psycopg connection.
        user_id: player whose solved levels to list.

    Returns:
        sorted tuple of solved level_id slugs.
    """
    sql = """
        SELECT level_id
          FROM best_runs
         WHERE user_id = %s
           AND rows_correct = total_rows
         ORDER BY level_id ASC;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        return tuple(row[0] for row in cur.fetchall())


def get_user_best_scores(
    conn: psycopg.Connection[Any],
    user_id: int,
) -> dict[str, int]:
    """returns a mapping of level_id to best score for user_id.

    Args:
        conn: open psycopg connection.
        user_id: player whose personal best scores to fetch.

    Returns:
        dict mapping level_id to best integer score.
    """
    sql = "SELECT level_id, score FROM best_runs WHERE user_id = %s;"
    with conn.cursor() as cur:
        cur.execute(sql, (user_id,))
        return {row[0]: int(row[1]) for row in cur.fetchall()}
