"""in-memory scoring latency tracking for v0.1 monitoring."""

from __future__ import annotations

import collections
import math
import threading
from typing import Any

DEFAULT_WINDOW_SIZE = 1000


def _percentile(sorted_values: list[float], fraction: float) -> float:
    index = max(0, math.ceil(fraction * len(sorted_values)) - 1)
    return round(sorted_values[index], 3)


class LatencyTracker:
    """thread-safe ring buffer tracking recent scoring latencies in ms."""

    def __init__(self, max_samples: int = DEFAULT_WINDOW_SIZE) -> None:
        """initializes the tracker with a bounded sample window."""
        if max_samples < 1:
            raise ValueError(
                f"max_samples must be at least 1, got {max_samples}."
            )
        self._lock = threading.Lock()
        self._samples: collections.deque[float] = collections.deque(
            maxlen=max_samples
        )
        self._total_count = 0

    def record(self, duration_ms: float) -> None:
        """records a single scoring duration in milliseconds.

        Args:
            duration_ms: elapsed scoring time in milliseconds.
        """
        with self._lock:
            self._samples.append(duration_ms)
            self._total_count += 1

    def snapshot(self) -> dict[str, Any]:
        """returns total count plus p50 and p95 latencies over recent samples.

        Returns:
            dictionary with count, window_count, p50_ms, and p95_ms keys.
        """
        with self._lock:
            total = self._total_count
            samples = sorted(self._samples)
        if not samples:
            return {
                "count": total,
                "window_count": 0,
                "p50_ms": None,
                "p95_ms": None,
            }
        return {
            "count": total,
            "window_count": len(samples),
            "p50_ms": _percentile(samples, 0.50),
            "p95_ms": _percentile(samples, 0.95),
        }
