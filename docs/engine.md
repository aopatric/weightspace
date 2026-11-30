# Engine & Level Data

Component doc for `shared/levels.json`, `shared/engine-test-vectors.json`, `backend/src/weightspace/levels.py`, and `backend/src/weightspace/engine.py`.

## Purpose
Provide a deterministic, server-authoritative forward pass and scoring engine for all v0.1 MLP puzzle levels, sharing the exact same level definitions and integer math rules as the TypeScript browser mirror (`frontend/src/engine.ts`).

## Exact integer arithmetic
Weights and biases are integers in `[-20, 20]`, where `1 unit = 0.05` (representing `[-1.00, 1.00]`). Computing in `int64` avoids floating-point drift between Python and JavaScript—especially around the `y == 0` decision boundary.

- **1-layer network** (`inputs -> y`):
  - `y = X @ W1 + b1` (output unit = `0.05`)
- **2-layer network** (`inputs -> hidden -> y`):
  - `z = X @ W1 + b1` (unit = `0.05`)
  - `h = max(0, z)` (ReLU, unit = `0.05`)
  - `y = h @ W2 + 20 * b2` (output unit = `0.05^2 = 0.0025`; `b2` is multiplied by `20` to match `h * W2`)
- **Prediction**: `1` iff `y > 0`, else `0`.

## Margin & scoring
- Per-row signed margin (in output units): `+y` when target is `1`, `-y` when target is `0`.
- `worst_margin_units = min(margins)`. A positive worst margin implies every row is strictly on the correct side of `0`.
- `margin_bonus`: `0` if `best_margin_units is None` or `worst_margin_units <= 0`. Otherwise:
  ```text
  effective = min(worst_margin_units, best_margin_units)
  bonus = (2 * 250 * num_rows * effective + best_margin_units) // (2 * best_margin_units)
  ```
  Integer half-up rounding matches JavaScript `Math.round()` on `.5` ties (avoiding Python's banker's rounding).
- `score = rows_correct * 1000 + margin_bonus + seconds_left`.

## Files
- `shared/levels.json`: Static definitions for all 43 v0.1 levels (25 First Steps, 18 A Hidden World; 24 with proven `best_margin_units`, 19 with `null`).
- `shared/engine-test-vectors.json`: 9 cross-language test cases covering zero weights, optimal solutions, `y == 0` boundaries, dead hidden neurons, partial margin rounding, and levels without a proven margin.
- `backend/src/weightspace/levels.py`: Immutable `Level` dataclass, structural validation (`LevelValidationError`), and cached loaders (`load_levels`, `get_level`).
- `backend/src/weightspace/engine.py`: Input validation (`EngineValidationError`), vectorized `int64` NumPy forward pass, `compute_margin_bonus`, and `evaluate(level, w, b, seconds_left) -> EvalResult`.

## Verification
- `uv run pytest` (39 unit tests across `tests/test_levels.py` and `tests/test_engine.py`).
- `uv run ruff check src tests`.
- Cross-checked all 24 SAT-proven optimal solutions from `weightspace-planning/tools/best-margin.json` against `evaluate()`.
