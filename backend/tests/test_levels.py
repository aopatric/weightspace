"""Unit tests for level loading and structural validation."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from weightspace.levels import (
    DEFAULT_LEVELS_PATH,
    UNIT_HIDDEN_LAYER,
    UNIT_SINGLE_LAYER,
    LevelValidationError,
    get_level,
    load_levels,
)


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


def _write_levels(tmp_path: Path, payload: Any) -> Path:
    file_path = tmp_path / "levels.json"
    file_path.write_text(json.dumps(payload), encoding="utf-8")
    return file_path


def test_loads_all_43_levels_and_categories() -> None:
    levels = load_levels()
    assert len(levels) == 43

    first_steps = [lvl for lvl in levels if lvl.category == "First Steps"]
    hidden_world = [lvl for lvl in levels if lvl.category == "A Hidden World"]
    assert len(first_steps) == 25
    assert len(hidden_world) == 18

    assert levels[0].id == "not"
    assert levels[25].id == "xor"
    assert levels[-1].id == "parity-of-3"


def test_level_lookup_by_id() -> None:
    levels = load_levels()
    assert len({lvl.id for lvl in levels}) == len(levels)

    xor = get_level("xor")
    assert xor.name == "XOR"
    assert xor.layers == (2, 2, 1)
    assert xor.has_hidden is True
    assert xor.output_unit == UNIT_HIDDEN_LAYER

    with pytest.raises(KeyError):
        get_level("does-not-exist")


def test_all_levels_have_valid_invariants() -> None:
    levels = load_levels()
    proven_count = 0

    for lvl in levels:
        assert lvl.type == "mlp"
        assert 1 <= lvl.num_inputs <= 3
        assert lvl.num_rows == 2**lvl.num_inputs
        assert lvl.inputs.dtype == np.int64
        assert lvl.targets.dtype == np.int64
        assert not lvl.inputs.flags.writeable
        assert not lvl.targets.flags.writeable
        assert lvl.output_unit == (UNIT_HIDDEN_LAYER if lvl.has_hidden else UNIT_SINGLE_LAYER)

        if lvl.best_margin_units is not None:
            assert lvl.best_margin_units > 0
            proven_count += 1

        w, b = lvl.zero_weights()
        assert tuple(w.keys()) == lvl.weight_keys
        assert tuple(b.keys()) == lvl.bias_keys
        assert all(v == 0 for v in w.values())
        assert all(v == 0 for v in b.values())

    assert proven_count == 24
    assert DEFAULT_LEVELS_PATH.exists()


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.update({"type": "cnn"}),
        lambda d: d.update({"layers": [4, 1], "names": [["x1", "x2", "x3", "x4"], ["y"]]}),
        lambda d: d.update({"names": [["x1", "x2"], ["y"]]}),
        lambda d: d.update({"names": [["x1"], ["out"]]}),
        lambda d: d.update({"rows": [[[0], 1], [[0], 0]]}),  # duplicate input row
        lambda d: d.update({"rows": [[[0], 1]]}),  # incomplete truth table
        lambda d: d.update({"rows": [[[0], 2], [[1], 0]]}),  # non-binary target
        lambda d: d.update({"time_limit": 0}),
        lambda d: d.update({"best_margin_units": 0}),
        lambda d: d.update({"best_margin_units": -5}),
    ],
)
def test_validation_rejects_malformed_level(tmp_path: Path, mutation: Any) -> None:
    raw = _valid_raw_level()
    mutation(raw)
    path = _write_levels(tmp_path, [raw])

    with pytest.raises(LevelValidationError):
        load_levels(path)


def test_validation_rejects_duplicate_level_ids(tmp_path: Path) -> None:
    a = _valid_raw_level()
    b = copy.deepcopy(a)
    path = _write_levels(tmp_path, [a, b])

    with pytest.raises(LevelValidationError, match="Duplicate level id"):
        load_levels(path)
