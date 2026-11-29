"""Level definitions, loading, and validation for weightspace."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

UNIT_SINGLE_LAYER: float = 0.05
UNIT_HIDDEN_LAYER: float = 0.0025
SUPPORTED_LEVEL_TYPES: frozenset[str] = frozenset({"mlp"})

# Repo layout: weightspace/backend/src/weightspace/levels.py -> weightspace/shared/levels.json
DEFAULT_LEVELS_PATH: Path = Path(__file__).resolve().parents[3] / "shared" / "levels.json"


class LevelValidationError(ValueError):
    """Raised when a level definition fails structural or semantic validation."""


@dataclass(frozen=True)
class Level:
    """Immutable specification of a single weightspace puzzle level."""

    id: str
    type: str
    category: str
    name: str
    description: str
    layers: tuple[int, ...]
    names: tuple[tuple[str, ...], ...]
    inputs: np.ndarray
    targets: np.ndarray
    time_limit: int
    best_margin_units: int | None

    @property
    def num_rows(self) -> int:
        return int(self.targets.shape[0])

    @property
    def num_inputs(self) -> int:
        return self.layers[0]

    @property
    def has_hidden(self) -> bool:
        return len(self.layers) == 3

    @property
    def output_unit(self) -> float:
        """Real-valued step size of one integer unit in the network's output."""
        return UNIT_HIDDEN_LAYER if self.has_hidden else UNIT_SINGLE_LAYER

    @property
    def weight_keys(self) -> tuple[str, ...]:
        """Expected weight dictionary keys in layer-major order (e.g. 'x1-h1')."""
        keys: list[str] = []
        for layer_idx in range(1, len(self.names)):
            for dst in self.names[layer_idx]:
                for src in self.names[layer_idx - 1]:
                    keys.append(f"{src}-{dst}")
        return tuple(keys)

    @property
    def bias_keys(self) -> tuple[str, ...]:
        """Expected bias dictionary keys in layer-major order (e.g. 'h1', 'y')."""
        return tuple(node for layer in self.names[1:] for node in layer)

    def zero_weights(self) -> tuple[dict[str, int], dict[str, int]]:
        """Return all-zero weight and bias dictionaries matching this level."""
        w = {key: 0 for key in self.weight_keys}
        b = {key: 0 for key in self.bias_keys}
        return w, b


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_level(level: Level) -> None:
    if not level.id or not isinstance(level.id, str):
        raise LevelValidationError("Level id must be a non-empty string.")
    if not level.name or not isinstance(level.name, str):
        raise LevelValidationError(f"Level '{level.id}': name must be a non-empty string.")
    if not level.category or not isinstance(level.category, str):
        raise LevelValidationError(f"Level '{level.id}': category must be a non-empty string.")
    if level.type not in SUPPORTED_LEVEL_TYPES:
        raise LevelValidationError(f"Level '{level.id}': unsupported type '{level.type}'.")

    if len(level.layers) not in (2, 3):
        raise LevelValidationError(
            f"Level '{level.id}': expected 2 or 3 layers, got {len(level.layers)}."
        )
    if not (1 <= level.layers[0] <= 3):
        raise LevelValidationError(
            f"Level '{level.id}': input count must be 1..3, got {level.layers[0]}."
        )
    if any(size < 1 for size in level.layers):
        raise LevelValidationError(f"Level '{level.id}': all layer sizes must be >= 1.")
    if level.layers[-1] != 1:
        raise LevelValidationError(
            f"Level '{level.id}': output layer must have size 1, got {level.layers[-1]}."
        )

    if len(level.names) != len(level.layers):
        raise LevelValidationError(f"Level '{level.id}': names length does not match layers.")
    seen_nodes: set[str] = set()
    for layer_idx, (expected_size, node_names) in enumerate(zip(level.layers, level.names)):
        if len(node_names) != expected_size:
            raise LevelValidationError(
                f"Level '{level.id}': layer {layer_idx} has {len(node_names)} names, "
                f"expected {expected_size}."
            )
        for node in node_names:
            if not node or node in seen_nodes:
                raise LevelValidationError(
                    f"Level '{level.id}': duplicate or empty node name '{node}'."
                )
            seen_nodes.add(node)
    if level.names[-1] != ("y",):
        raise LevelValidationError(
            f"Level '{level.id}': output node must be named 'y', got {level.names[-1]}."
        )

    expected_rows = 2 ** level.layers[0]
    if level.inputs.shape != (expected_rows, level.layers[0]):
        raise LevelValidationError(
            f"Level '{level.id}': inputs shape {level.inputs.shape} != "
            f"({expected_rows}, {level.layers[0]})."
        )
    if level.targets.shape != (expected_rows,):
        raise LevelValidationError(
            f"Level '{level.id}': targets shape {level.targets.shape} != ({expected_rows},)."
        )
    if not np.all((level.inputs == 0) | (level.inputs == 1)):
        raise LevelValidationError(f"Level '{level.id}': inputs must be binary (0 or 1).")
    if not np.all((level.targets == 0) | (level.targets == 1)):
        raise LevelValidationError(f"Level '{level.id}': targets must be binary (0 or 1).")

    unique_rows = {tuple(int(v) for v in row) for row in level.inputs}
    if len(unique_rows) != expected_rows:
        raise LevelValidationError(
            f"Level '{level.id}': truth table must contain all {expected_rows} unique input rows."
        )

    if not _is_strict_int(level.time_limit) or level.time_limit <= 0:
        raise LevelValidationError(
            f"Level '{level.id}': time_limit must be a positive int, got {level.time_limit!r}."
        )
    if level.best_margin_units is not None and (
        not _is_strict_int(level.best_margin_units) or level.best_margin_units <= 0
    ):
        raise LevelValidationError(
            f"Level '{level.id}': best_margin_units must be None or a positive int, "
            f"got {level.best_margin_units!r}."
        )


def _parse_level(raw: dict[str, Any]) -> Level:
    rows = raw["rows"]
    inputs = np.asarray([row[0] for row in rows], dtype=np.int64)
    targets = np.asarray([row[1] for row in rows], dtype=np.int64)
    inputs.setflags(write=False)
    targets.setflags(write=False)

    level = Level(
        id=raw["id"],
        type=raw["type"],
        category=raw["category"],
        name=raw["name"],
        description=raw["description"],
        layers=tuple(raw["layers"]),
        names=tuple(tuple(layer) for layer in raw["names"]),
        inputs=inputs,
        targets=targets,
        time_limit=raw["time_limit"],
        best_margin_units=raw["best_margin_units"],
    )
    _validate_level(level)
    return level


@lru_cache(maxsize=4)
def _load_levels_cached(resolved_path: Path) -> tuple[tuple[Level, ...], dict[str, Level]]:
    raw_levels = json.loads(resolved_path.read_text(encoding="utf-8"))
    if not isinstance(raw_levels, list) or not raw_levels:
        raise LevelValidationError("levels.json must contain a non-empty JSON array.")

    levels: list[Level] = []
    by_id: dict[str, Level] = {}
    for entry in raw_levels:
        level = _parse_level(entry)
        if level.id in by_id:
            raise LevelValidationError(f"Duplicate level id '{level.id}'.")
        levels.append(level)
        by_id[level.id] = level

    return tuple(levels), by_id


def load_levels(path: Path | None = None) -> tuple[Level, ...]:
    """Load and validate all levels from disk (cached by resolved path)."""
    resolved = (path or DEFAULT_LEVELS_PATH).resolve()
    levels, _ = _load_levels_cached(resolved)
    return levels


def get_level(level_id: str, path: Path | None = None) -> Level:
    """Look up a single level by its slug id. Raises KeyError if not found."""
    resolved = (path or DEFAULT_LEVELS_PATH).resolve()
    _, by_id = _load_levels_cached(resolved)
    if level_id not in by_id:
        raise KeyError(f"Unknown level id: '{level_id}'")
    return by_id[level_id]
