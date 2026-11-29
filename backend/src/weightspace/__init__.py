"""Core package for weightspace."""

from weightspace.engine import (
    EngineValidationError,
    EvalResult,
    compute_margin_bonus,
    evaluate,
)
from weightspace.levels import (
    DEFAULT_LEVELS_PATH,
    Level,
    LevelValidationError,
    get_level,
    load_levels,
)

__all__ = [
    "DEFAULT_LEVELS_PATH",
    "EngineValidationError",
    "EvalResult",
    "Level",
    "LevelValidationError",
    "compute_margin_bonus",
    "evaluate",
    "get_level",
    "load_levels",
]
