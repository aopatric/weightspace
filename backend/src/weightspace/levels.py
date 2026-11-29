"""level definitions, loading, and validation for weightspace."""

from __future__ import annotations

import dataclasses
import functools
import json
import pathlib
from typing import Any

import numpy as np

UNIT_SINGLE_LAYER: float = 0.05
UNIT_HIDDEN_LAYER: float = 0.0025
SUPPORTED_LEVEL_TYPES: frozenset[str] = frozenset({"mlp"})

# repo layout: backend/src/weightspace/levels.py -> shared/levels.json
DEFAULT_LEVELS_PATH: pathlib.Path = (
    pathlib.Path(__file__).resolve().parents[3] / "shared" / "levels.json"
)


class LevelValidationError(ValueError):
    """invalid structural or semantic level definition."""


@dataclasses.dataclass(frozen=True)
class Level:
    """immutable specification of a single weightspace puzzle level.

    Attributes:
        id: unique slug identifier for the level.
        type: architecture family (currently only "mlp").
        category: display section such as "First Steps".
        name: human-readable puzzle title.
        description: short prompt describing the target function.
        layers: node counts per layer, from inputs to output.
        names: node labels per layer, matching layers in shape.
        inputs: read-only int64 array of binary truth-table inputs.
        targets: read-only int64 array of expected binary outputs.
        time_limit: maximum allowed run duration in seconds.
        best_margin_units: proven optimal margin in output units, or None.
    """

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
        """number of rows in the level's truth table."""
        return int(self.targets.shape[0])

    @property
    def num_inputs(self) -> int:
        """number of binary inputs to the network."""
        return self.layers[0]

    @property
    def has_hidden(self) -> bool:
        """whether the level includes a hidden layer."""
        return len(self.layers) == 3

    @property
    def output_unit(self) -> float:
        """real-valued step size of one integer unit in the network output."""
        return UNIT_HIDDEN_LAYER if self.has_hidden else UNIT_SINGLE_LAYER

    @property
    def weight_keys(self) -> tuple[str, ...]:
        """expected weight dictionary keys in layer-major order."""
        keys: list[str] = []
        for layer_idx in range(1, len(self.names)):
            for target_node in self.names[layer_idx]:
                for source_node in self.names[layer_idx - 1]:
                    keys.append(f"{source_node}-{target_node}")
        return tuple(keys)

    @property
    def bias_keys(self) -> tuple[str, ...]:
        """expected bias dictionary keys in layer-major order."""
        keys: list[str] = []
        for layer in self.names[1:]:
            keys.extend(layer)
        return tuple(keys)

    def zero_weights(self) -> tuple[dict[str, int], dict[str, int]]:
        """returns all-zero weight and bias dictionaries matching this level.

        Returns:
            a tuple (weights, biases) mapping each expected key to 0.
        """
        weights = dict.fromkeys(self.weight_keys, 0)
        biases = dict.fromkeys(self.bias_keys, 0)
        return weights, biases


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_metadata(level: Level) -> None:
    if not level.id or not isinstance(level.id, str):
        raise LevelValidationError("Level id must be a non-empty string.")
    if not level.name or not isinstance(level.name, str):
        raise LevelValidationError(
            f"Level '{level.id}': name must be a non-empty string."
        )
    if not level.category or not isinstance(level.category, str):
        raise LevelValidationError(
            f"Level '{level.id}': category must be a non-empty string."
        )
    if level.type not in SUPPORTED_LEVEL_TYPES:
        raise LevelValidationError(
            f"Level '{level.id}': unsupported type '{level.type}'."
        )


def _validate_architecture(level: Level) -> None:
    if len(level.layers) not in (2, 3):
        raise LevelValidationError(
            f"Level '{level.id}': expected 2 or 3 layers, "
            f"got {len(level.layers)}."
        )
    if not (1 <= level.layers[0] <= 3):
        raise LevelValidationError(
            f"Level '{level.id}': input count must be 1..3, "
            f"got {level.layers[0]}."
        )
    if any(size < 1 for size in level.layers):
        raise LevelValidationError(
            f"Level '{level.id}': all layer sizes must be >= 1."
        )
    if level.layers[-1] != 1:
        raise LevelValidationError(
            f"Level '{level.id}': output layer must have size 1, "
            f"got {level.layers[-1]}."
        )
    if len(level.names) != len(level.layers):
        raise LevelValidationError(
            f"Level '{level.id}': names length does not match layers."
        )

    seen_nodes: set[str] = set()
    layer_pairs = zip(level.layers, level.names, strict=True)
    for layer_idx, (expected_size, node_names) in enumerate(layer_pairs):
        if len(node_names) != expected_size:
            raise LevelValidationError(
                f"Level '{level.id}': layer {layer_idx} has "
                f"{len(node_names)} names, expected {expected_size}."
            )
        for node in node_names:
            if not node or node in seen_nodes:
                raise LevelValidationError(
                    f"Level '{level.id}': duplicate or empty node name "
                    f"'{node}'."
                )
            seen_nodes.add(node)

    if level.names[-1] != ("y",):
        raise LevelValidationError(
            f"Level '{level.id}': output node must be named 'y', "
            f"got {level.names[-1]}."
        )


def _validate_truth_table(level: Level) -> None:
    expected_rows = 2 ** level.layers[0]
    if level.inputs.shape != (expected_rows, level.layers[0]):
        raise LevelValidationError(
            f"Level '{level.id}': inputs shape {level.inputs.shape} != "
            f"({expected_rows}, {level.layers[0]})."
        )
    if level.targets.shape != (expected_rows,):
        raise LevelValidationError(
            f"Level '{level.id}': targets shape {level.targets.shape} != "
            f"({expected_rows},)."
        )
    if not np.all((level.inputs == 0) | (level.inputs == 1)):
        raise LevelValidationError(
            f"Level '{level.id}': inputs must be binary (0 or 1)."
        )
    if not np.all((level.targets == 0) | (level.targets == 1)):
        raise LevelValidationError(
            f"Level '{level.id}': targets must be binary (0 or 1)."
        )

    unique_rows = {tuple(int(val) for val in row) for row in level.inputs}
    if len(unique_rows) != expected_rows:
        raise LevelValidationError(
            f"Level '{level.id}': truth table must contain all "
            f"{expected_rows} unique input rows."
        )


def _validate_timing_and_margin(level: Level) -> None:
    if not _is_strict_int(level.time_limit) or level.time_limit <= 0:
        raise LevelValidationError(
            f"Level '{level.id}': time_limit must be a positive int, "
            f"got {level.time_limit!r}."
        )
    if level.best_margin_units is not None and (
        not _is_strict_int(level.best_margin_units)
        or level.best_margin_units <= 0
    ):
        raise LevelValidationError(
            f"Level '{level.id}': best_margin_units must be None or a "
            f"positive int, got {level.best_margin_units!r}."
        )


def _validate_level(level: Level) -> None:
    _validate_metadata(level)
    _validate_architecture(level)
    _validate_truth_table(level)
    _validate_timing_and_margin(level)


def _parse_level(raw: dict[str, Any]) -> Level:
    rows = raw["rows"]
    inputs = np.asarray([row[0] for row in rows], dtype=np.int64)
    targets = np.asarray([row[1] for row in rows], dtype=np.int64)

    # freeze arrays so cached Level instances cannot be mutated by callers.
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


@functools.lru_cache(maxsize=4)
def _load_levels_cached(
    resolved_path: pathlib.Path,
) -> tuple[tuple[Level, ...], dict[str, Level]]:
    raw_levels = json.loads(resolved_path.read_text(encoding="utf-8"))
    if not isinstance(raw_levels, list) or not raw_levels:
        raise LevelValidationError(
            "levels.json must contain a non-empty JSON array."
        )

    parsed_levels: list[Level] = []
    levels_by_id: dict[str, Level] = {}
    for entry in raw_levels:
        level = _parse_level(entry)
        if level.id in levels_by_id:
            raise LevelValidationError(f"Duplicate level id '{level.id}'.")
        parsed_levels.append(level)
        levels_by_id[level.id] = level

    return tuple(parsed_levels), levels_by_id


def load_levels(path: pathlib.Path | None = None) -> tuple[Level, ...]:
    """loads and validates all levels from disk, cached by resolved path.

    Args:
        path: optional path to a levels JSON file. defaults to
            DEFAULT_LEVELS_PATH when None.

    Returns:
        an ordered tuple of validated Level objects.

    Raises:
        LevelValidationError: if the file is empty, malformed, or fails
            structural validation.
    """
    resolved = (path or DEFAULT_LEVELS_PATH).resolve()
    parsed_levels, _ = _load_levels_cached(resolved)
    return parsed_levels


def get_level(level_id: str, path: pathlib.Path | None = None) -> Level:
    """looks up a single validated level by its slug id.

    Args:
        level_id: slug identifier of the level (for example, "xor").
        path: optional path to a levels JSON file. defaults to
            DEFAULT_LEVELS_PATH when None.

    Returns:
        the matching Level instance.

    Raises:
        KeyError: if no level with level_id exists.
        LevelValidationError: if the levels file fails validation.
    """
    resolved = (path or DEFAULT_LEVELS_PATH).resolve()
    _, levels_by_id = _load_levels_cached(resolved)
    if level_id not in levels_by_id:
        raise KeyError(f"Unknown level id: '{level_id}'")
    return levels_by_id[level_id]
