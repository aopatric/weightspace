"""pydantic request and response schemas for the weightspace API."""

from __future__ import annotations

import datetime
import uuid

import pydantic

from weightspace import levels
from weightspace.db import queries


class UserResponse(pydantic.BaseModel):
    """public user profile returned to the browser."""

    user_id: int
    display_name: str
    solved_level_ids: list[str] = pydantic.Field(default_factory=list)
    best_scores: dict[str, int] = pydantic.Field(default_factory=dict)

    @classmethod
    def from_user(
        cls,
        user: queries.User,
        solved_level_ids: tuple[str, ...] = (),
        best_scores: dict[str, int] | None = None,
    ) -> UserResponse:
        """builds a UserResponse from a database User record."""
        return cls(
            user_id=user.user_id,
            display_name=user.display_name,
            solved_level_ids=list(solved_level_ids),
            best_scores=dict(best_scores) if best_scores else {},
        )


class MeResponse(pydantic.BaseModel):
    """current authenticated user, or None for guests."""

    user: UserResponse | None


class LevelResponse(pydantic.BaseModel):
    """serialized puzzle level specification."""

    id: str
    type: str
    category: str
    name: str
    description: str
    layers: list[int]
    names: list[list[str]]
    inputs: list[list[int]]
    targets: list[int]
    time_limit: int
    best_margin_units: int | None

    @classmethod
    def from_level(cls, level: levels.Level) -> LevelResponse:
        """builds a LevelResponse from an immutable Level dataclass."""
        return cls(
            id=level.id,
            type=level.type,
            category=level.category,
            name=level.name,
            description=level.description,
            layers=list(level.layers),
            names=[list(layer) for layer in level.names],
            inputs=level.inputs.tolist(),
            targets=level.targets.tolist(),
            time_limit=level.time_limit,
            best_margin_units=level.best_margin_units,
        )


class StartRunResponse(pydantic.BaseModel):
    """server-owned clock payload returned when starting a level."""

    run_id: uuid.UUID
    level_id: str
    started_at: datetime.datetime
    expires_at: datetime.datetime
    time_limit: int


class SubmitRunRequest(pydantic.BaseModel):
    """integer weight and bias submission payload."""

    weights: dict[str, int]
    biases: dict[str, int]


class SubmitRunResponse(pydantic.BaseModel):
    """official server-scored result and updated leaderboard rank."""

    run_id: uuid.UUID
    level_id: str
    score: int
    rows_correct: int
    total_rows: int
    worst_margin_units: int
    margin_bonus: int
    seconds_left: int
    submitted_at: datetime.datetime
    my_rank: int | None
    prev_rank: int | None = None
    prev_best_score: int | None = None


class LeaderboardEntryResponse(pydantic.BaseModel):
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

    @classmethod
    def from_entry(
        cls, entry: queries.LeaderboardEntry
    ) -> LeaderboardEntryResponse:
        """builds a LeaderboardEntryResponse from a DB LeaderboardEntry."""
        return cls(
            rank=entry.rank,
            user_id=entry.user_id,
            display_name=entry.display_name,
            run_id=entry.run_id,
            score=entry.score,
            rows_correct=entry.rows_correct,
            total_rows=entry.total_rows,
            worst_margin_units=entry.worst_margin_units,
            margin_bonus=entry.margin_bonus,
            seconds_left=entry.seconds_left,
            submitted_at=entry.submitted_at,
        )


class LeaderboardResponse(pydantic.BaseModel):
    """paginated leaderboard slice plus caller's rank when signed in."""

    level_id: str
    entries: list[LeaderboardEntryResponse]
    total_players: int
    my_rank: int | None
