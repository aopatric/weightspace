"""exact integer forward pass, margin, and scoring engine for weightspace.

all weights and biases are represented as integers in [-20, 20], where
1 unit = 0.05. using exact int64 arithmetic guarantees bit-for-bit parity
between the python server and the typescript browser mirror:

- 1-layer network (inputs -> y):
      y = X @ W1 + b1                      (units of 0.05)
- 2-layer network (inputs -> hidden -> y):
      z = X @ W1 + b1                      (units of 0.05)
      h = max(0, z)                        (units of 0.05)
      y = h @ W2 + 20 * b2                 (units of 0.05^2 = 0.0025)
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence

import numpy as np

from weightspace import levels

MIN_WEIGHT_UNIT: int = -20
MAX_WEIGHT_UNIT: int = 20
BIAS_SCALE_HIDDEN: int = 20
POINTS_PER_CORRECT_ROW: int = 1000
MAX_BONUS_PER_ROW: int = 250
TIME_WEIGHT: int = 1


class EngineValidationError(ValueError):
    """invalid network weights, biases, or timing input."""


@dataclasses.dataclass(frozen=True)
class _MlpParams:
    """validated int64 parameter arrays for a 1- or 2-layer MLP."""

    w1: np.ndarray  # shape (num_inputs, first_layer_size)
    b1: np.ndarray  # shape (first_layer_size,)
    w2: np.ndarray | None  # shape (num_hidden, 1) if hidden else None
    b2: int | None  # scalar output bias unit if hidden else None


@dataclasses.dataclass(frozen=True)
class EvalResult:
    """complete evaluation breakdown for a single network submission.

    Attributes:
        rows_correct: count of truth-table rows predicted correctly.
        total_rows: total number of rows in the level's truth table.
        predictions: binary predictions (0 or 1) per truth-table row.
        outputs_units: raw integer output per row in level output units.
        hidden_z_units: pre-ReLU hidden activations per row, or None.
        hidden_a_units: post-ReLU hidden activations per row, or None.
        worst_margin_units: minimum signed margin across all rows.
        margin_bonus: integer margin bonus points awarded.
        seconds_left: validated remaining time in seconds.
        score: total official score for the run.
    """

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
        """whether every truth-table row is predicted correctly."""
        return self.rows_correct == self.total_rows


def _require_int_in_range(
    value: object, label: str, min_value: int, max_value: int
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise EngineValidationError(
            f"{label} must be an int, got {type(value).__name__}."
        )
    if not (min_value <= value <= max_value):
        raise EngineValidationError(
            f"{label} must be in [{min_value}, {max_value}], got {value}."
        )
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


def _build_weight_matrix(
    weights: Mapping[str, int],
    source_names: Sequence[str],
    target_names: Sequence[str],
) -> np.ndarray:
    rows: list[list[int]] = []
    for source_node in source_names:
        row: list[int] = []
        for target_node in target_names:
            key = f"{source_node}-{target_node}"
            row.append(
                _require_int_in_range(
                    weights[key],
                    f"weight '{key}'",
                    MIN_WEIGHT_UNIT,
                    MAX_WEIGHT_UNIT,
                )
            )
        rows.append(row)
    return np.array(rows, dtype=np.int64)


def _pack_mlp_params(
    level: levels.Level,
    weights: Mapping[str, int],
    biases: Mapping[str, int],
) -> _MlpParams:
    _validate_exact_keys(weights, level.weight_keys, "weight")
    _validate_exact_keys(biases, level.bias_keys, "bias")

    input_names = level.names[0]
    first_targets = level.names[1]
    w1 = _build_weight_matrix(weights, input_names, first_targets)
    b1 = np.array(
        [
            _require_int_in_range(
                biases[node],
                f"bias '{node}'",
                MIN_WEIGHT_UNIT,
                MAX_WEIGHT_UNIT,
            )
            for node in first_targets
        ],
        dtype=np.int64,
    )

    if not level.has_hidden:
        return _MlpParams(w1=w1, b1=b1, w2=None, b2=None)

    output_name = level.names[2][0]
    w2 = _build_weight_matrix(weights, first_targets, [output_name])
    b2 = _require_int_in_range(
        biases[output_name],
        f"bias '{output_name}'",
        MIN_WEIGHT_UNIT,
        MAX_WEIGHT_UNIT,
    )
    return _MlpParams(w1=w1, b1=b1, w2=w2, b2=b2)


def _forward_mlp(
    level: levels.Level, params: _MlpParams
) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
    if not level.has_hidden:
        # (num_rows, num_inputs) @ (num_inputs, 1) + (1,) -> (num_rows,)
        outputs = (level.inputs @ params.w1 + params.b1).reshape(-1)
        return outputs, None, None

    if params.w2 is None or params.b2 is None:
        raise EngineValidationError(
            "Hidden-layer level requires second-layer weights and bias."
        )
    hidden_z = level.inputs @ params.w1 + params.b1
    hidden_a = np.maximum(0, hidden_z)
    outputs = (hidden_a @ params.w2).reshape(-1) + BIAS_SCALE_HIDDEN * params.b2
    return outputs, hidden_z, hidden_a


def _to_int_matrix(
    array: np.ndarray | None,
) -> tuple[tuple[int, ...], ...] | None:
    if array is None:
        return None
    return tuple(tuple(int(val) for val in row) for row in array)


def compute_margin_bonus(
    worst_margin_units: int,
    best_margin_units: int | None,
    num_rows: int,
) -> int:
    """computes the margin bonus using exact integer half-up rounding.

    uses `(2 * numerator + denom) // (2 * denom)` instead of float `round()` so
    python and javascript `Math.round()` agree identically on `.5` ties.

    Args:
        worst_margin_units: minimum signed margin across all truth-table rows.
        best_margin_units: proven optimal margin for the level, or None if
            unproven.
        num_rows: number of rows in the level's truth table.

    Returns:
        integer bonus points in [0, MAX_BONUS_PER_ROW * num_rows].
    """
    if best_margin_units is None or worst_margin_units <= 0:
        return 0
    effective = min(worst_margin_units, best_margin_units)
    numerator = MAX_BONUS_PER_ROW * num_rows * effective
    return (2 * numerator + best_margin_units) // (2 * best_margin_units)


def evaluate(
    level: levels.Level,
    weights: Mapping[str, int],
    biases: Mapping[str, int],
    seconds_left: int = 0,
) -> EvalResult:
    """validates parameters, runs the forward pass, and computes the score.

    Args:
        level: validated Level specification to evaluate against.
        weights: mapping from weight key (for example, "x1-y") to integer units
            in [-20, 20].
        biases: mapping from node name (for example, "y") to integer units in
            [-20, 20].
        seconds_left: remaining run time in [0, level.time_limit].

    Returns:
        an EvalResult containing accuracy, activations, margin, and total score.

    Raises:
        EngineValidationError: if level.type is unsupported or any weight,
            bias, or timing input is out of range or malformed.
    """
    if level.type != "mlp":
        raise EngineValidationError(f"Unsupported level type '{level.type}'.")

    valid_seconds = _require_int_in_range(
        seconds_left, "seconds_left", 0, level.time_limit
    )
    params = _pack_mlp_params(level, weights, biases)
    outputs, hidden_z, hidden_a = _forward_mlp(level, params)

    predictions = (outputs > 0).astype(np.int64)
    rows_correct = int(np.sum(predictions == level.targets))

    # signed margin per row: positive iff strictly on the correct side of 0.
    margins = np.where(level.targets == 1, outputs, -outputs)
    worst_margin_units = int(np.min(margins))

    margin_bonus = compute_margin_bonus(
        worst_margin_units=worst_margin_units,
        best_margin_units=level.best_margin_units,
        num_rows=level.num_rows,
    )
    score = (
        rows_correct * POINTS_PER_CORRECT_ROW
        + margin_bonus
        + TIME_WEIGHT * valid_seconds
    )

    return EvalResult(
        rows_correct=rows_correct,
        total_rows=level.num_rows,
        predictions=tuple(int(pred) for pred in predictions),
        outputs_units=tuple(int(out) for out in outputs),
        hidden_z_units=_to_int_matrix(hidden_z),
        hidden_a_units=_to_int_matrix(hidden_a),
        worst_margin_units=worst_margin_units,
        margin_bonus=margin_bonus,
        seconds_left=valid_seconds,
        score=score,
    )
