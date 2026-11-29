"""Exact integer forward pass, margin, and scoring engine for weightspace.

All weights and biases are represented as integers in [-20, 20], where 1 unit = 0.05.
Using exact int64 arithmetic guarantees bit-for-bit parity between the Python server
and the TypeScript browser mirror:

- 1-layer network (inputs -> y):
      y = X @ W1 + b1                      (units of 0.05)
- 2-layer network (inputs -> hidden -> y):
      z = X @ W1 + b1                      (units of 0.05)
      h = max(0, z)                        (units of 0.05)
      y = h @ W2 + 20 * b2                 (units of 0.05^2 = 0.0025)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from weightspace.levels import Level

MIN_WEIGHT_UNIT: int = -20
MAX_WEIGHT_UNIT: int = 20
BIAS_SCALE_HIDDEN: int = 20
POINTS_PER_CORRECT_ROW: int = 1000
MAX_BONUS_PER_ROW: int = 250
TIME_WEIGHT: int = 1


class EngineValidationError(ValueError):
    """Raised when submitted weights, biases, or timing inputs are invalid."""


@dataclass(frozen=True)
class _MlpParams:
    """Validated int64 parameter arrays for a 1- or 2-layer MLP."""

    w1: np.ndarray  # shape (nin, n1)
    b1: np.ndarray  # shape (n1,)
    w2: np.ndarray | None  # shape (nh, 1) if hidden else None
    b2: int | None  # scalar output bias unit if hidden else None


@dataclass(frozen=True)
class EvalResult:
    """Complete evaluation breakdown for a single network submission."""

    rows_correct: int
    total_rows: int
    predictions: tuple[int, ...]
    outputs_units: tuple[int, ...]
    hidden_z_units: tuple[tuple[int, ...], ...] | None
    hidden_a_units: tuple[tuple[int, ...], ...] | None
    worst_margin_units: int
    margin_bonus: int
    seconds_left: int
    score: int

    @property
    def is_solved(self) -> bool:
        return self.rows_correct == self.total_rows


def _require_int_in_range(value: object, label: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise EngineValidationError(f"{label} must be an int, got {type(value).__name__}.")
    if not (lo <= value <= hi):
        raise EngineValidationError(f"{label} must be in [{lo}, {hi}], got {value}.")
    return value


def _validate_exact_keys(
    mapping: Mapping[str, int], expected: tuple[str, ...], kind: str
) -> None:
    expected_set = set(expected)
    actual_set = set(mapping.keys())
    missing = sorted(expected_set - actual_set)
    extra = sorted(actual_set - expected_set)
    if missing or extra:
        parts: list[str] = []
        if missing:
            parts.append(f"missing {missing}")
        if extra:
            parts.append(f"unexpected {extra}")
        raise EngineValidationError(f"Invalid {kind} keys: {', '.join(parts)}.")


def _pack_mlp_params(
    level: Level, w: Mapping[str, int], b: Mapping[str, int]
) -> _MlpParams:
    _validate_exact_keys(w, level.weight_keys, "weight")
    _validate_exact_keys(b, level.bias_keys, "bias")

    in_names = level.names[0]
    first_dst = level.names[1]
    w1 = np.array(
        [
            [
                _require_int_in_range(
                    w[f"{src}-{dst}"], f"weight '{src}-{dst}'", MIN_WEIGHT_UNIT, MAX_WEIGHT_UNIT
                )
                for dst in first_dst
            ]
            for src in in_names
        ],
        dtype=np.int64,
    )
    b1 = np.array(
        [
            _require_int_in_range(b[dst], f"bias '{dst}'", MIN_WEIGHT_UNIT, MAX_WEIGHT_UNIT)
            for dst in first_dst
        ],
        dtype=np.int64,
    )

    if not level.has_hidden:
        return _MlpParams(w1=w1, b1=b1, w2=None, b2=None)

    out_name = level.names[2][0]
    w2 = np.array(
        [
            [
                _require_int_in_range(
                    w[f"{h}-{out_name}"],
                    f"weight '{h}-{out_name}'",
                    MIN_WEIGHT_UNIT,
                    MAX_WEIGHT_UNIT,
                )
            ]
            for h in first_dst
        ],
        dtype=np.int64,
    )
    b2 = _require_int_in_range(
        b[out_name], f"bias '{out_name}'", MIN_WEIGHT_UNIT, MAX_WEIGHT_UNIT
    )
    return _MlpParams(w1=w1, b1=b1, w2=w2, b2=b2)


def _forward_mlp(
    level: Level, params: _MlpParams
) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
    """Run vectorized int64 forward pass over all truth-table rows."""
    if not level.has_hidden:
        # (R, nin) @ (nin, 1) + (1,) -> (R,)
        outputs = (level.inputs @ params.w1 + params.b1).reshape(-1)
        return outputs, None, None

    assert params.w2 is not None and params.b2 is not None
    hidden_z = level.inputs @ params.w1 + params.b1  # (R, nh), units of 0.05
    hidden_a = np.maximum(0, hidden_z)  # ReLU, units of 0.05
    outputs = (hidden_a @ params.w2).reshape(-1) + BIAS_SCALE_HIDDEN * params.b2
    return outputs, hidden_z, hidden_a


def compute_margin_bonus(
    worst_margin_units: int, best_margin_units: int | None, num_rows: int
) -> int:
    """Compute the margin bonus using exact integer half-up rounding.

    Uses `(2 * numerator + denom) // (2 * denom)` instead of float `round()` so
    Python and JavaScript `Math.round()` agree identically on `.5` ties.
    """
    if best_margin_units is None or worst_margin_units <= 0:
        return 0
    effective = min(worst_margin_units, best_margin_units)
    numerator = MAX_BONUS_PER_ROW * num_rows * effective
    return (2 * numerator + best_margin_units) // (2 * best_margin_units)


def evaluate(
    level: Level,
    w: Mapping[str, int],
    b: Mapping[str, int],
    seconds_left: int = 0,
) -> EvalResult:
    """Validate parameters, run the forward pass, and compute the official score."""
    if level.type != "mlp":
        raise EngineValidationError(f"Unsupported level type '{level.type}'.")

    valid_seconds = _require_int_in_range(seconds_left, "seconds_left", 0, level.time_limit)
    params = _pack_mlp_params(level, w, b)
    outputs, hidden_z, hidden_a = _forward_mlp(level, params)

    predictions = (outputs > 0).astype(np.int64)
    rows_correct = int(np.sum(predictions == level.targets))

    # Signed margin per row: positive iff strictly on the correct side of 0.
    margins = np.where(level.targets == 1, outputs, -outputs)
    worst_margin_units = int(np.min(margins))

    margin_bonus = compute_margin_bonus(
        worst_margin_units=worst_margin_units,
        best_margin_units=level.best_margin_units,
        num_rows=level.num_rows,
    )
    score = rows_correct * POINTS_PER_CORRECT_ROW + margin_bonus + TIME_WEIGHT * valid_seconds

    return EvalResult(
        rows_correct=rows_correct,
        total_rows=level.num_rows,
        predictions=tuple(int(p) for p in predictions),
        outputs_units=tuple(int(y) for y in outputs),
        hidden_z_units=(
            tuple(tuple(int(v) for v in row) for row in hidden_z)
            if hidden_z is not None
            else None
        ),
        hidden_a_units=(
            tuple(tuple(int(v) for v in row) for row in hidden_a)
            if hidden_a is not None
            else None
        ),
        worst_margin_units=worst_margin_units,
        margin_bonus=margin_bonus,
        seconds_left=valid_seconds,
        score=score,
    )
