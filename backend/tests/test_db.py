"""unit and postgresql integration tests for weightspace.db."""

from __future__ import annotations

import datetime
import os
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from weightspace import engine
from weightspace.db import connection, migrate, queries

DEFAULT_TEST_DB_URL = (
    "postgresql://weightspace:weightspace_dev_password"
    "@127.0.0.1:5432/weightspace_test"
)


def _sample_eval(
    *,
    score: int = 4500,
    rows_correct: int = 4,
    total_rows: int = 4,
    worst_margin_units: int = 10,
    margin_bonus: int = 400,
    seconds_left: int = 100,
) -> engine.EvalResult:
    return engine.EvalResult(
        rows_correct=rows_correct,
        total_rows=total_rows,
        predictions=(0,) * total_rows,
        outputs_units=(worst_margin_units,) * total_rows,
        hidden_z_units=None,
        hidden_a_units=None,
        worst_margin_units=worst_margin_units,
        margin_bonus=margin_bonus,
        seconds_left=seconds_left,
        score=score,
    )


@pytest.fixture(scope="session")
def test_db_url() -> str:
    return os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DB_URL)


@pytest.fixture(scope="session")
def migrated_db_url(test_db_url: str) -> str:
    try:
        with psycopg.connect(test_db_url, connect_timeout=3) as conn:
            migrate.apply_migrations(conn)
    except psycopg.OperationalError as exc:
        pytest.skip(
            f"Postgres test DB unavailable at {test_db_url}: {exc}. "
            "Start it with `docker compose up -d`."
        )
    return test_db_url


@pytest.fixture
def db_conn(migrated_db_url: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(migrated_db_url) as conn:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(
                "TRUNCATE best_runs, runs, active_runs, sessions, users "
                "RESTART IDENTITY CASCADE;"
            )
        yield conn


# --- pure unit tests (no postgres required) ---


def test_hash_session_token_deterministic_and_fixed_length() -> None:
    digest = queries.hash_session_token("secret-token-value")
    assert len(digest) == 64
    assert digest == queries.hash_session_token("secret-token-value")
    assert digest != queries.hash_session_token("other-token-value")


def test_hash_session_token_rejects_empty() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        queries.hash_session_token("")


def test_get_database_url_reads_env_and_rejects_blank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WEIGHTSPACE_TEST_URL", "  postgresql://localhost/db  ")
    assert (
        connection.get_database_url("WEIGHTSPACE_TEST_URL")
        == "postgresql://localhost/db"
    )
    monkeypatch.setenv("WEIGHTSPACE_TEST_URL", "   ")
    with pytest.raises(connection.DatabaseConfigError):
        connection.get_database_url("WEIGHTSPACE_TEST_URL")


def test_create_pool_validates_bounds() -> None:
    with pytest.raises(connection.DatabaseConfigError, match="min_size"):
        connection.create_pool("postgresql://localhost/db", min_size=0)
    with pytest.raises(connection.DatabaseConfigError, match="max_size"):
        connection.create_pool(
            "postgresql://localhost/db", min_size=5, max_size=2
        )


# --- postgres integration tests ---


def test_migrations_are_idempotent(db_conn: psycopg.Connection[Any]) -> None:
    assert migrate.apply_migrations(db_conn) == []


def test_connection_pool_executes_query(migrated_db_url: str) -> None:
    with (
        connection.create_pool(migrated_db_url, min_size=1, max_size=2) as pool,
        pool.connection() as conn,
        conn.cursor() as cur,
    ):
        cur.execute("SELECT 1;")
        assert cur.fetchone() == (1,)


def test_user_upsert_get_and_cascade_delete(
    db_conn: psycopg.Connection[Any],
) -> None:
    created = queries.upsert_github_user(db_conn, 1001, "alice")
    assert created.github_id == 1001
    assert created.display_name == "alice"

    updated = queries.upsert_github_user(db_conn, 1001, "alice_renamed")
    assert updated.user_id == created.user_id
    assert updated.display_name == "alice_renamed"
    assert queries.get_user(db_conn, created.user_id) == updated

    # attach session, active run, and completed run to verify cascade delete.
    token_hash = queries.hash_session_token("tok-1")
    now = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.UTC)
    queries.create_session(
        db_conn,
        created.user_id,
        token_hash,
        now + datetime.timedelta(hours=1),
        created_at=now,
    )
    active = queries.start_run(
        db_conn, created.user_id, "and-gate", 120, started_at=now
    )
    queries.complete_run(
        db_conn,
        run_id=active.run_id,
        user_id=created.user_id,
        eval_result=_sample_eval(),
        weights_payload={"weights": {"x1-y": 10}, "biases": {"y": -5}},
        submitted_at=now + datetime.timedelta(seconds=20),
    )
    queries.start_run(db_conn, created.user_id, "or-gate", 120, started_at=now)

    assert queries.delete_user(db_conn, created.user_id) is True
    assert queries.delete_user(db_conn, created.user_id) is False
    assert queries.get_user(db_conn, created.user_id) is None
    assert queries.get_user_by_session(db_conn, token_hash, now=now) is None
    assert queries.get_active_run(db_conn, created.user_id) is None
    assert queries.get_user_rank(db_conn, "and-gate", created.user_id) is None


def test_user_display_name_check_constraint(
    db_conn: psycopg.Connection[Any],
) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        queries.upsert_github_user(db_conn, 2001, "")
    with pytest.raises(psycopg.errors.CheckViolation):
        queries.upsert_github_user(db_conn, 2002, "a" * 65)


def test_session_lifecycle_and_expiry(
    db_conn: psycopg.Connection[Any],
) -> None:
    user = queries.upsert_github_user(db_conn, 3001, "bob")
    now = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.UTC)
    valid_hash = queries.hash_session_token("valid-tok")
    expired_hash = queries.hash_session_token("expired-tok")

    queries.create_session(
        db_conn,
        user.user_id,
        valid_hash,
        now + datetime.timedelta(hours=1),
        created_at=now,
    )
    queries.create_session(
        db_conn,
        user.user_id,
        expired_hash,
        now + datetime.timedelta(seconds=10),
        created_at=now,
    )

    later = now + datetime.timedelta(minutes=5)
    assert queries.get_user_by_session(db_conn, valid_hash, now=later) == user
    assert queries.get_user_by_session(db_conn, expired_hash, now=later) is None

    assert queries.purge_expired_sessions(db_conn, now=later) == 1
    assert queries.delete_session(db_conn, valid_hash) is True
    assert queries.delete_session(db_conn, valid_hash) is False
    assert queries.get_user_by_session(db_conn, valid_hash, now=later) is None


def test_active_run_replacement_and_abandon(
    db_conn: psycopg.Connection[Any],
) -> None:
    user = queries.upsert_github_user(db_conn, 4001, "carol")
    t0 = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.UTC)

    first = queries.start_run(
        db_conn, user.user_id, "and-gate", 120, started_at=t0
    )
    assert queries.get_active_run(db_conn, user.user_id) == first

    # switching levels replaces the active run with a new run_id.
    second = queries.start_run(
        db_conn,
        user.user_id,
        "xor-gate",
        180,
        started_at=t0 + datetime.timedelta(seconds=10),
    )
    assert second.run_id != first.run_id
    assert second.level_id == "xor-gate"
    assert queries.get_active_run(db_conn, user.user_id) == second

    assert queries.abandon_run(db_conn, user.user_id) is True
    assert queries.abandon_run(db_conn, user.user_id) is False
    assert queries.get_active_run(db_conn, user.user_id) is None


def test_complete_run_is_atomic_and_prevents_double_submit(
    db_conn: psycopg.Connection[Any],
) -> None:
    alice = queries.upsert_github_user(db_conn, 5001, "alice")
    bob = queries.upsert_github_user(db_conn, 5002, "bob")
    t0 = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.UTC)

    active = queries.start_run(
        db_conn, alice.user_id, "and-gate", 120, started_at=t0
    )
    payload = {"weights": {"x1-y": 20, "x2-y": 20}, "biases": {"y": -30}}

    # wrong user cannot submit alice's run.
    with pytest.raises(queries.ActiveRunNotFoundError):
        queries.complete_run(
            db_conn,
            run_id=active.run_id,
            user_id=bob.user_id,
            eval_result=_sample_eval(),
            weights_payload=payload,
            submitted_at=t0 + datetime.timedelta(seconds=20),
        )

    saved = queries.complete_run(
        db_conn,
        run_id=active.run_id,
        user_id=alice.user_id,
        eval_result=_sample_eval(score=4500),
        weights_payload=payload,
        submitted_at=t0 + datetime.timedelta(seconds=20),
    )
    assert saved.run_id == active.run_id
    assert saved.weights_json == payload
    assert queries.get_active_run(db_conn, alice.user_id) is None

    # double submit fails cleanly.
    with pytest.raises(queries.ActiveRunNotFoundError):
        queries.complete_run(
            db_conn,
            run_id=active.run_id,
            user_id=alice.user_id,
            eval_result=_sample_eval(score=4500),
            weights_payload=payload,
            submitted_at=t0 + datetime.timedelta(seconds=21),
        )

    # nonexistent run_id fails cleanly.
    with pytest.raises(queries.ActiveRunNotFoundError):
        queries.complete_run(
            db_conn,
            run_id=uuid.uuid4(),
            user_id=alice.user_id,
            eval_result=_sample_eval(score=4500),
            weights_payload=payload,
            submitted_at=t0 + datetime.timedelta(seconds=22),
        )


def test_best_runs_upsert_and_leaderboard_ordering(
    db_conn: psycopg.Connection[Any],
) -> None:
    alice = queries.upsert_github_user(db_conn, 6001, "alice")
    bob = queries.upsert_github_user(db_conn, 6002, "bob")
    carol = queries.upsert_github_user(db_conn, 6003, "carol")
    dave = queries.upsert_github_user(db_conn, 6004, "dave")
    t0 = datetime.datetime(2026, 11, 29, 12, 0, tzinfo=datetime.UTC)

    def submit(
        user: queries.User, score: int, offset_s: int, level_id: str = "xor"
    ) -> queries.Run:
        start = t0 + datetime.timedelta(seconds=offset_s)
        active = queries.start_run(
            db_conn, user.user_id, level_id, 120, started_at=start
        )
        return queries.complete_run(
            db_conn,
            run_id=active.run_id,
            user_id=user.user_id,
            eval_result=_sample_eval(score=score),
            weights_payload={"weights": {}, "biases": {}},
            submitted_at=start + datetime.timedelta(seconds=5),
        )

    # alice: 4000, then lower 3500 (ignored in best_runs), then tied 4000
    # (keeps earlier submitted_at), then higher 4800 (updates best_runs).
    alice_r1 = submit(alice, 4000, 0)
    submit(alice, 3500, 10)
    submit(alice, 4000, 20)
    page_mid = queries.get_leaderboard_page(db_conn, "xor")
    assert page_mid.entries[0].run_id == alice_r1.run_id
    assert page_mid.entries[0].score == 4000

    alice_best = submit(alice, 4800, 30)

    # bob and carol tie at 4500; bob submitted earlier so bob ranks above carol.
    bob_best = submit(bob, 4500, 40)
    carol_best = submit(carol, 4500, 50)

    # unrelated level should not pollute "xor" leaderboard.
    submit(dave, 5000, 60, level_id="and")

    page1 = queries.get_leaderboard_page(db_conn, "xor", limit=2, offset=0)
    assert page1.total_players == 3
    assert [e.user_id for e in page1.entries] == [alice.user_id, bob.user_id]
    assert [e.rank for e in page1.entries] == [1, 2]
    assert page1.entries[0].run_id == alice_best.run_id
    assert page1.entries[1].run_id == bob_best.run_id

    page2 = queries.get_leaderboard_page(db_conn, "xor", limit=2, offset=2)
    assert page2.total_players == 3
    assert len(page2.entries) == 1
    assert page2.entries[0].rank == 3
    assert page2.entries[0].run_id == carol_best.run_id

    # out-of-range offset still reports total_players.
    empty_page = queries.get_leaderboard_page(db_conn, "xor", limit=2, offset=9)
    assert empty_page.total_players == 3
    assert empty_page.entries == ()

    # jump-to-my-rank checks.
    assert queries.get_user_rank(db_conn, "xor", alice.user_id) == 1
    assert queries.get_user_rank(db_conn, "xor", bob.user_id) == 2
    assert queries.get_user_rank(db_conn, "xor", carol.user_id) == 3
    assert queries.get_user_rank(db_conn, "xor", dave.user_id) is None

    # all 4 of alice's runs are still preserved in runs history.
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM runs WHERE user_id = %s;", (alice.user_id,)
        )
        assert cur.fetchone() == (4,)

    # solved level ids only include levels where rows_correct == total_rows.
    assert queries.get_solved_level_ids(db_conn, alice.user_id) == ("xor",)
    partial_start = queries.start_run(
        db_conn, alice.user_id, "and", 120, started_at=t0
    )
    queries.complete_run(
        db_conn,
        run_id=partial_start.run_id,
        user_id=alice.user_id,
        eval_result=_sample_eval(score=2000, rows_correct=2, total_rows=4),
        weights_payload={"weights": {}, "biases": {}},
        submitted_at=t0 + datetime.timedelta(seconds=5),
    )
    assert queries.get_solved_level_ids(db_conn, alice.user_id) == ("xor",)
