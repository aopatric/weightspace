"""unit tests for level loading and structural validation."""

from __future__ import annotations

import copy
import json
import pathlib
from typing import Any

import numpy as np
import pytest

from weightspace import levels


def _valid_raw_level() -> dict[str, Any]:
    return {
        "id": "sample-not",
        "type": "mlp",
        "category": "First Steps",
        "name": "Sample NOT",
        "description": "Invert x1.",
        "layers": [1, 1],
        "names": [["x1"], ["y"]],
        "rows": [[[0], 1], [[1], 0]],
        "time_limit": 90,
        "best_margin_units": 10,
    }


def _write_levels(tmp_path: pathlib.Path, payload: Any) -> pathlib.Path:
    file_path = tmp_path / "levels.json"
    file_path.write_text(json.dumps(payload), encoding="utf-8")
    return file_path


def test_loads_all_43_levels_and_categories() -> None:
    all_levels = levels.load_levels()
    assert len(all_levels) == 43

    first_steps = [
        level for level in all_levels if level.category == "First Steps"
    ]
    hidden_world = [
        level for level in all_levels if level.category == "A Hidden World"
    ]
    assert len(first_steps) == 25
    assert len(hidden_world) == 18

    assert all_levels[0].id == "not"
    assert all_levels[25].id == "xor"
    assert all_levels[-1].id == "parity-of-3"


def test_level_lookup_by_id() -> None:
    all_levels = levels.load_levels()
    assert len({level.id for level in all_levels}) == len(all_levels)

    xor = levels.get_level("xor")
    assert xor.name == "XOR"
    assert xor.layers == (2, 2, 1)
    assert xor.has_hidden is True
    assert xor.output_unit == levels.UNIT_HIDDEN_LAYER

    with pytest.raises(KeyError):
        levels.get_level("does-not-exist")


def test_all_levels_have_valid_invariants() -> None:
    all_levels = levels.load_levels()
    proven_count = 0

    for level in all_levels:
        assert level.type == "mlp"
        assert 1 <= level.num_inputs <= 3
        assert level.num_rows == 2**level.num_inputs
        assert level.inputs.dtype == np.int64
        assert level.targets.dtype == np.int64
        assert not level.inputs.flags.writeable
        assert not level.targets.flags.writeable
        expected_unit = (
            levels.UNIT_HIDDEN_LAYER
            if level.has_hidden
            else levels.UNIT_SINGLE_LAYER
        )
        assert level.output_unit == expected_unit

        if level.best_margin_units is not None:
            assert level.best_margin_units > 0
            proven_count += 1

        weights, biases = level.zero_weights()
        assert tuple(weights.keys()) == level.weight_keys
        assert tuple(biases.keys()) == level.bias_keys
        assert all(val == 0 for val in weights.values())
        assert all(val == 0 for val in biases.values())

    assert proven_count == 24
    assert levels.DEFAULT_LEVELS_PATH.exists()


@pytest.mark.parametrize(
    "overrides",
    [
        {"type": "cnn"},
        {"layers": [4, 1], "names": [["x1", "x2", "x3", "x4"], ["y"]]},
        {"names": [["x1", "x2"], ["y"]]},
        {"names": [["x1"], ["out"]]},
        {"rows": [[[0], 1], [[0], 0]]},  # duplicate input row
        {"rows": [[[0], 1]]},  # incomplete truth table
        {"rows": [[[0], 2], [[1], 0]]},  # non-binary target
        {"time_limit": 0},
        {"best_margin_units": 0},
        {"best_margin_units": -5},
    ],
)
def test_validation_rejects_malformed_level(
    tmp_path: pathlib.Path, overrides: dict[str, Any]
) -> None:
    raw = _valid_raw_level()
    raw.update(overrides)
    path = _write_levels(tmp_path, [raw])

    with pytest.raises(levels.LevelValidationError):
        levels.load_levels(path)


def test_validation_rejects_duplicate_level_ids(
    tmp_path: pathlib.Path,
) -> None:
    first = _valid_raw_level()
    second = copy.deepcopy(first)
    path = _write_levels(tmp_path, [first, second])

    with pytest.raises(levels.LevelValidationError, match="Duplicate level id"):
        levels.load_levels(path)
