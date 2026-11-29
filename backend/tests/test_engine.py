"""unit tests for the exact integer forward-pass and scoring engine."""

from __future__ import annotations

import dataclasses
import json
import pathlib
from typing import Any

import pytest

from weightspace import engine, levels

VECTORS_PATH: pathlib.Path = (
    levels.DEFAULT_LEVELS_PATH.parent / "engine-test-vectors.json"
)
SHARED_VECTORS: list[dict[str, Any]] = json.loads(
    VECTORS_PATH.read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", SHARED_VECTORS, ids=lambda case: case["name"])
def test_shared_engine_vectors(case: dict[str, Any]) -> None:
    level = levels.get_level(case["level_id"])
    result = engine.evaluate(
        level, case["w"], case["b"], seconds_left=case["seconds_left"]
    )
    expected = case["expected"]

    assert result.rows_correct == expected["rows_correct"]
    assert result.total_rows == expected["total_rows"]
    assert list(result.predictions) == expected["predictions"]
    assert list(result.outputs_units) == expected["outputs_units"]

    if expected["hidden_z_units"] is None:
        assert result.hidden_z_units is None
        assert result.hidden_a_units is None
    else:
        assert result.hidden_z_units is not None
        assert result.hidden_a_units is not None
        assert [list(row) for row in result.hidden_z_units] == expected[
            "hidden_z_units"
        ]
        assert [list(row) for row in result.hidden_a_units] == expected[
            "hidden_a_units"
        ]

    assert result.worst_margin_units == expected["worst_margin_units"]
    assert result.margin_bonus == expected["margin_bonus"]
    assert result.score == expected["score"]
    assert result.is_solved == (
        expected["rows_correct"] == expected["total_rows"]
    )


def test_zero_weights_baseline_across_all_levels() -> None:
    for level in levels.load_levels():
        weights, biases = level.zero_weights()
        result = engine.evaluate(level, weights, biases, seconds_left=0)

        expected_correct = int((level.targets == 0).sum())
        assert all(out == 0 for out in result.outputs_units)
        assert all(pred == 0 for pred in result.predictions)
        assert result.rows_correct == expected_correct
        assert result.worst_margin_units <= 0
        assert result.margin_bonus == 0
        assert result.score == expected_correct * engine.POINTS_PER_CORRECT_ROW


def test_margin_bonus_rounding_and_caps() -> None:
    # no proven optimum or non-positive margin -> 0 bonus.
    assert (
        engine.compute_margin_bonus(
            worst_margin_units=10, best_margin_units=None, num_rows=4
        )
        == 0
    )
    assert (
        engine.compute_margin_bonus(
            worst_margin_units=0, best_margin_units=10, num_rows=4
        )
        == 0
    )
    assert (
        engine.compute_margin_bonus(
            worst_margin_units=-5, best_margin_units=10, num_rows=4
        )
        == 0
    )

    # exact .5 tie: 250 * 1 * 1 / 4 = 62.5 -> half-up to 63 (not banker's 62).
    assert (
        engine.compute_margin_bonus(
            worst_margin_units=1, best_margin_units=4, num_rows=1
        )
        == 63
    )

    # exact optimum gives full bonus; exceeding optimum caps at full bonus.
    full_bonus = engine.MAX_BONUS_PER_ROW * 4
    assert (
        engine.compute_margin_bonus(
            worst_margin_units=10, best_margin_units=10, num_rows=4
        )
        == full_bonus
    )
    assert (
        engine.compute_margin_bonus(
            worst_margin_units=15, best_margin_units=10, num_rows=4
        )
        == full_bonus
    )


@pytest.mark.parametrize(
    ("weights_override", "biases_override", "seconds_left"),
    [
        ({"x1-y": 21}, None, 0),  # weight above +20
        ({"x1-y": -21}, None, 0),  # weight below -20
        ({"x1-y": 1.0}, None, 0),  # float weight
        ({"x1-y": True}, None, 0),  # bool weight
        ({}, None, 0),  # missing weight key
        ({"x1-y": 0, "x2-y": 0}, None, 0),  # extra weight key
        (None, {"y": 21}, 0),  # bias out of range
        (None, {}, 0),  # missing bias key
        (None, {"y": 0, "h1": 0}, 0),  # extra bias key
        (None, None, -1),  # negative seconds_left
        (None, None, 91),  # seconds_left above NOT's 90s limit
        (None, None, 10.5),  # float seconds_left
        (None, None, True),  # bool seconds_left
    ],
)
def test_validation_rejects_invalid_inputs(
    weights_override: Any, biases_override: Any, seconds_left: Any
) -> None:
    level = levels.get_level("not")
    weights, biases = level.zero_weights()
    if weights_override is not None:
        weights = weights_override
    if biases_override is not None:
        biases = biases_override

    with pytest.raises(engine.EngineValidationError):
        engine.evaluate(level, weights, biases, seconds_left=seconds_left)


def test_unsupported_level_type_raises() -> None:
    level = dataclasses.replace(levels.get_level("not"), type="cnn")
    weights, biases = level.zero_weights()

    with pytest.raises(
        engine.EngineValidationError, match="Unsupported level type"
    ):
        engine.evaluate(level, weights, biases)
